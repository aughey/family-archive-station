"""Bounded unencoded frame history and timestamped pre/post capture windows."""
from collections import deque
from dataclasses import dataclass, field
import datetime as dt
import json
import math
import os
import threading
import time

from .common import sync_dir, write_json


class CaptureClock:
    def __init__(self):
        self.clock_id = getattr(time, 'CLOCK_BOOTTIME', time.CLOCK_MONOTONIC if hasattr(time, 'CLOCK_MONOTONIC') else None)
        self.utc_offset_ns = time.time_ns()-self.now_ns()

    def now_ns(self):
        return time.clock_gettime_ns(self.clock_id) if self.clock_id is not None else time.monotonic_ns()

    def utc(self, stamp):
        return dt.datetime.fromtimestamp((stamp+self.utc_offset_ns)/1e9, dt.timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def validate(camera, keyboard, monitor):
    if camera.get('capture_mode', 'continuous') not in ('continuous', 'triggered'):
        raise ValueError('camera.capture_mode must be continuous or triggered')
    if camera.get('capture_mode') != 'triggered':
        return
    if camera.get('preview_only') or not monitor.get('live_preview'):
        raise ValueError('triggered capture requires live preview and cannot be preview-only')
    required_keys = {82, 79, 80} if camera.get('document_workflow', False) else {96}
    if not keyboard.get('enabled') or not required_keys.issubset(keyboard.get('key_codes', [79, 80, 82, 96])):
        raise ValueError('triggered capture requires the configured document/capture keypad keys')
    if type(camera.get('max_frames_per_side', 5)) is not int or not 1 <= camera.get('max_frames_per_side', 5) <= 5:
        raise ValueError('max_frames_per_side must be between 1 and 5')
    before, after = camera.get('pre_trigger_seconds', .5), camera.get('post_trigger_seconds', .5)
    if any(type(n) not in (int, float) or not math.isfinite(n) or not 0 < n <= 2 for n in (before, after)):
        raise ValueError('pre/post trigger seconds must be finite numbers greater than 0 and at most 2')
    budget = camera.get('burst_buffer_bytes', 512*1024*1024)
    if type(budget) is not int or not 1_000_000 <= budget <= 1024*1024*1024:
        raise ValueError('burst_buffer_bytes must be an integer between 1 MB and 1 GiB')
    required = camera['width']*camera['height']*3*(math.ceil((before+.25)*monitor.get('preview_fps', 8))+1)
    if budget < required:
        raise ValueError(f'burst_buffer_bytes must be at least {required} for the requested pre-trigger history')


@dataclass
class Frame:
    sequence: int
    clock_ns: int
    timestamp: str
    pixels: object
    metadata: dict
    size: int
    state: str = 'buffered'
    filename: str | None = None
    jobs: dict = field(default_factory=dict)
    in_history: bool = True


@dataclass
class SaveJob:
    frame: Frame
    context: dict | None = None
    state: str = 'queued'
    filename: str | None = None

    @property
    def sequence(self): return self.frame.sequence
    @property
    def clock_ns(self): return self.frame.clock_ns
    @property
    def timestamp(self): return self.frame.timestamp
    @property
    def pixels(self): return self.frame.pixels
    @property
    def metadata(self): return dict(self.frame.metadata, _capture_target=self.context) if self.context else self.frame.metadata


@dataclass
class Window:
    sequence: int
    event: dict
    start: int
    end: int
    frames: list = field(default_factory=list)
    reasons: list = field(default_factory=list)
    sealed: bool = False
    context: dict | None = None
    pre_count: int = 0
    post_count: int = 0
    limited: bool = False


class BurstBuffer:
    def __init__(self, session, config, clock, enqueue, error):
        self.session, self.config, self.clock = session, config, clock
        self.enqueue, self.error = enqueue, error
        c = config['camera']
        self.pre = round(c.get('pre_trigger_seconds', .5)*1e9)
        self.post = round(c.get('post_trigger_seconds', .5)*1e9)
        self.limit = c.get('burst_buffer_bytes', 512*1024*1024)
        self.max_frames = c.get('max_frames_per_side', 5)
        self.history = deque()
        self.pending = {}
        self.windows = []
        self.lock = threading.RLock()
        self.first = self.latest = None
        self.intervals = deque(maxlen=32)
        self.used = self.peak = self.selected = self.overruns = 0
        self.requested = self.completed = self.incomplete = 0
        self.directory = session/'captures'
        self.directory.mkdir(exist_ok=True)
        if any(self.directory.iterdir()):
            raise FileExistsError('capture manifest directory must be empty')
        self.journal = (self.directory/'triggers.jsonl').open('xb')
        sync_dir(self.directory, config['durable'])

    def _release(self, frame):
        if frame.pixels is not None:
            if hasattr(frame.pixels, 'close'):
                frame.pixels.close()
            frame.pixels = None
            self.used -= frame.size

    @staticmethod
    def context_key(context):
        return f"{context['directory']}:{context.get('rotation_degrees', 0)}" if context else None

    def _select(self, window, frame):
        before = frame.clock_ns < window.start+self.pre
        count = window.pre_count if before else window.post_count
        if count >= self.max_frames:
            window.limited = True
            return
        if before: window.pre_count += 1
        else: window.post_count += 1
        key = self.context_key(window.context)
        job = frame.jobs.get(key)
        if job is None:
            job = SaveJob(frame, window.context, 'missing' if frame.state == 'missing' else 'queued')
            frame.jobs[key] = job
            if job.state == 'queued':
                self.selected += 1
                identity = (frame.sequence, key) if key else frame.sequence
                self.pending[identity] = job
                if not self.enqueue(job):
                    job.state = 'missing'
                    self.pending.pop(identity)
                    self.error(f'capture queue full; lost selected frame {frame.sequence}')
        window.frames.append(job)

    def trigger(self, event, stamp, context=None):
        with self.lock:
            self.requested += 1
            window = Window(self.requested, dict(event), stamp-self.pre, stamp+self.post, context=dict(context) if context else None)
            if self.first is None or self.first > window.start:
                window.reasons.append('pre-trigger history was not ready')
            record = dict(sequence=window.sequence, trigger_event=window.event, clock_id='CLOCK_BOOTTIME',
                          window_start_ns=window.start, window_end_ns=window.end, target=window.context)
            self.journal.write((json.dumps(record)+'\n').encode())
            self.journal.flush()
            if self.config['durable']:
                os.fsync(self.journal.fileno())
            if len(self.windows) >= 32:
                window.reasons.append('too many pending captures')
                window.sealed = True
            else:
                before = [f for f in self.history if window.start <= f.clock_ns < stamp]
                after = [f for f in self.history if stamp <= f.clock_ns <= window.end]
                window.limited = len(before) > self.max_frames or len(after) > self.max_frames
                for frame in before[-self.max_frames:]+after[:self.max_frames]:
                    self._select(window, frame)
                if self.latest is not None and self.latest > window.end:
                    window.sealed = True
            self.windows.append(window)
            self._finalize()
            return window.sequence

    def add(self, sequence, stamp, timestamp, pixels, metadata):
        with self.lock:
            if self.latest is not None and stamp <= self.latest:
                raise RuntimeError('camera sensor timestamps did not increase')
            if self.latest is not None:
                self.intervals.append(stamp-self.latest)
            self.first = stamp if self.first is None else self.first
            self.latest = stamp
            # Extra history covers normal delivery delay between exposure/input
            # timestamps and their processing by the acquisition thread.
            while self.history and self.history[0].clock_ns < stamp-self.pre-250_000_000:
                old = self.history.popleft()
                old.in_history = False
                if not any(job.state == 'queued' for job in old.jobs.values()):
                    self._release(old)
            size = int(pixels.nbytes) if hasattr(pixels, 'nbytes') else pixels.width*pixels.height*3
            frame = Frame(sequence, stamp, timestamp, pixels, metadata, size)
            self.used += size
            if self.used > self.limit:
                self._release(frame)
                frame.state = 'missing'
                self.overruns += 1
                self.error(f'burst RAM budget exhausted; cannot retain frame {sequence}')
            self.peak = max(self.peak, self.used)
            self.history.append(frame)
            for window in self.windows:
                if not window.sealed and window.start <= stamp <= window.end:
                    self._select(window, frame)
                if stamp > window.end:
                    window.sealed = True
            self._finalize()

    def saved(self, sequence, filename, context=None):
        with self.lock:
            key = self.context_key(context)
            identity = (sequence, key) if key else sequence
            job = self.pending.pop(identity)
            job.filename, job.state = filename, 'saved'
            if not job.frame.in_history and not any(j.state == 'queued' for j in job.frame.jobs.values()):
                self._release(job.frame)
            self._finalize()

    def finish_collection(self):
        with self.lock:
            for window in self.windows:
                if not window.sealed:
                    window.sealed = True
                    if self.latest is None or self.latest < window.end:
                        window.reasons.append('capture stopped before post-trigger window finished')
            self._finalize()

    def _finalize(self):
        for window in list(self.windows):
            if not window.sealed or any(f.state == 'queued' for f in window.frames):
                continue
            reasons = list(window.reasons)
            if not window.frames:
                reasons.append('no frames in requested window')
            if any(f.state == 'missing' for f in window.frames):
                reasons.append('one or more requested frames could not be saved')
            # Discrete frames need not fall exactly on either window boundary.
            tolerance = round(1.75e9/self.config.get('monitor', {}).get('preview_fps', 8))
            if self.intervals:
                measured = sorted(self.intervals)[len(self.intervals)//2]
                tolerance = max(tolerance, round(1.75*measured))
            points = [f.clock_ns for f in window.frames]
            if window.pre_count < self.max_frames: points.insert(0, window.start)
            if window.post_count < self.max_frames: points.append(window.end)
            if any(b-a > tolerance for a,b in zip(points, points[1:])):
                reasons.append('frame coverage has a gap')
            manifest = dict(schema_version=1, sequence=window.sequence, trigger_event=window.event,
                            clock_id='CLOCK_BOOTTIME', window_start_ns=window.start, window_end_ns=window.end,
                            window_start=self.clock.utc(window.start), window_end=self.clock.utc(window.end),
                            complete=not reasons, reasons=reasons, target=window.context,
                            max_frames_per_side=self.max_frames, frame_cap_applied=window.limited,
                            frames=[dict(sequence=f.sequence, timestamp=f.timestamp, clock_ns=f.clock_ns,
                                         filename=f.filename, state=f.state) for f in window.frames])
            write_json(self.directory/f'{window.sequence:06}.json', manifest, self.config['durable'], immutable=True)
            if window.context:
                write_json(self.session/window.context['directory']/'capture.json', manifest, self.config['durable'], immutable=True)
            self.windows.remove(window)
            if reasons:
                self.incomplete += 1
                self.error(f'capture {window.sequence} incomplete: '+ '; '.join(reasons))
            else:
                self.completed += 1

    def metrics(self):
        with self.lock:
            ready = (self.first is not None and self.latest-self.first >= self.pre
                     and all(f.state != 'missing' for f in self.history if f.clock_ns >= self.latest-self.pre))
            return dict(capture_mode='triggered', captures_requested=self.requested, captures_complete=self.completed,
                        captures_incomplete=self.incomplete, captures_pending=len(self.windows), frames_selected=self.selected,
                        burst_buffer_bytes=self.used, burst_buffer_peak_bytes=self.peak, burst_buffer_limit_bytes=self.limit,
                        buffer_overruns=self.overruns, armed=ready)

    def close(self):
        with self.lock:
            # A failed encoder can leave queued work; publish incomplete manifests
            # rather than silently losing the corresponding trigger requests.
            try:
                for job in self.pending.values():
                    job.state = 'missing'
                    self._release(job.frame)
                self.pending.clear()
                self.finish_collection()
            finally:
                for frame in self.history:
                    self._release(frame)
                self.history.clear()
                self.journal.close()
