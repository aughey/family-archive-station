"""In-process microphone input and lossless, timestamped page WAV routing."""
from array import array
from collections import deque
import ctypes
import json
import math
import os
from pathlib import Path
import queue
import threading
import time
import wave

from .common import Status, publish_new, temporary, write_json
from .documents import remove_pending_page

NS = 1_000_000_000


def library_path():
    return Path(__file__).resolve().parent.parent/'target/release/libarchive_audio.so'


class NativeInput:
    def __init__(self, config):
        self.lib = ctypes.CDLL(str(library_path()))
        pointer, size, u64 = ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint64
        self.lib.archive_audio_open.argtypes = [ctypes.c_char_p, pointer, size]
        self.lib.archive_audio_open.restype = pointer
        self.lib.archive_audio_read.argtypes = [pointer, pointer, size, ctypes.POINTER(u64), ctypes.POINTER(u64), ctypes.c_uint32]
        self.lib.archive_audio_read.restype = ctypes.c_int32
        self.lib.archive_audio_stats.argtypes = [pointer, pointer]
        self.lib.archive_audio_error.argtypes = [pointer, pointer, size]
        for name in ('archive_audio_stop', 'archive_audio_close'):
            getattr(self.lib, name).argtypes = [pointer]
            getattr(self.lib, name).restype = None
        self.lib.archive_audio_stats.restype = None
        self.error_buffer = ctypes.create_string_buffer(2048)
        self.handle = self.lib.archive_audio_open(json.dumps(config).encode(), self.error_buffer, len(self.error_buffer))
        if not self.handle:
            raise RuntimeError(self.error_buffer.value.decode(errors='replace'))
        self.capacity = max(192000, config['sample_rate_hz']*2)
        self.buffer = (ctypes.c_int16*self.capacity)()
        self.stopped = False

    def read(self):
        stamp, offset = ctypes.c_uint64(), ctypes.c_uint64()
        count = self.lib.archive_audio_read(self.handle, self.buffer, self.capacity, ctypes.byref(stamp), ctypes.byref(offset), 20)
        if count == -1:
            return False
        if count < 0:
            raise RuntimeError(f'native audio read failed ({count})')
        if count == 0:
            return None
        return stamp.value, offset.value, ctypes.string_at(self.buffer, count*2)

    def stats(self):
        values = (ctypes.c_uint64*4)()
        self.lib.archive_audio_stats(self.handle, values)
        return tuple(values)

    def error(self):
        if self.lib.archive_audio_error(self.handle, self.error_buffer, len(self.error_buffer)) == 1:
            return self.error_buffer.value.decode(errors='replace')
        return None

    def stop(self):
        if not self.stopped:
            self.lib.archive_audio_stop(self.handle)
            self.stopped = True

    def close(self):
        self.lib.archive_audio_close(self.handle)
        self.handle = None


class SimulatedInput:
    def __init__(self, config, clock):
        self.rate, self.clock = config['sample_rate_hz'], clock
        self.start, self.offset, self.stopped = clock.now_ns(), 0, False
        self.count = max(1, self.rate//100)

    def read(self):
        if self.stopped:
            return False
        stamp = self.start+self.offset*NS//self.rate
        delay = (stamp-self.clock.now_ns())/NS
        if delay > 0:
            time.sleep(min(.02, delay))
            return None
        result = (stamp, self.offset, bytes(self.count*2))
        self.offset += self.count
        return result

    def stats(self):
        return self.offset, 0, 0, 0

    def error(self):
        return None

    def stop(self):
        self.stopped = True

    def close(self):
        pass


class PageAudioWriter:
    """Split PCM blocks at page boundaries, without dropping or duplicating samples."""
    def __init__(self, session, config, clock, error):
        self.session, self.config, self.clock, self.error = session, config, clock, error
        self.rate = config['audio']['sample_rate_hz']
        self.structured = config.get('documents', {}).get('enabled', False)
        self.target = None
        self.boundaries = []
        self.next_numbers = {}
        self.writer = None
        self.pending_gaps = []
        self.expected = self.written = self.finalized_samples = self.finalized_bytes = self.finalized = 0
        self.last_clock = None
        self.current_number = self.last_finalized = None
        self.previous_last_finalized = None
        self.target_finalized = self.target_samples = self.target_bytes = 0
        # Document narration rotates at page events, not the old timed interval.
        self.limit = 1_500_000_000 if self.structured else max(1, round(config['audio']['segment_seconds']*self.rate))

    def boundary(self, target, stamp):
        self.boundaries.append((stamp, dict(target)))
        self.boundaries.sort(key=lambda item: item[0])

    def _directory(self):
        if self.structured:
            return self.session/(self.target['directory'] if self.target else 'unassigned')/'audio'
        return self.session/'audio'

    def _open(self, stamp, offset):
        directory = self._directory()
        directory.mkdir(parents=True, exist_ok=True)
        if str(directory) not in self.next_numbers:
            existing = [int(p.name.lstrip('.').split('.')[0]) for p in directory.iterdir()
                        if p.name.lstrip('.').split('.')[0].isdigit()]
            self.next_numbers[str(directory)] = max(existing, default=0)+1
        number = self.next_numbers[str(directory)]
        self.next_numbers[str(directory)] = number+1
        self.current_number = number
        self.destination = directory/f'{number:06}.wav'
        self.temp = temporary(self.destination)
        self.writer = wave.open(str(self.temp), 'wb')
        self.writer.setparams((1, 2, self.rate, 0, 'NONE', 'not compressed'))
        self.count, self.start_clock, self.start_offset = 0, stamp, offset
        self.gaps, self.pending_gaps = self.pending_gaps, []

    def finish(self, discard=False):
        if self.writer is None:
            return
        self.writer.close()
        self.writer = None
        if discard:
            self.temp.unlink()
            return
        publish_new(self.temp, self.destination, self.config['durable'])
        context = {key: self.target[key] for key in ('document_id', 'page_id') if self.target and key in self.target}
        metadata = dict(schema_version=1, sequence=self.current_number, filename=self.destination.name,
                        start_time=self.clock.utc(self.start_clock), sample_rate_hz=self.rate, channels=1,
                        bits_per_sample=16, sample_count=self.count, duration_seconds=self.count/self.rate,
                        timestamp_basis='callback_arrival_minus_block_duration',
                        clock_id='CLOCK_BOOTTIME', start_clock_ns=self.start_clock,
                        end_clock_ns=self.start_clock+self.count*NS//self.rate,
                        sample_offset=self.start_offset, discontinuities=self.gaps, **context)
        write_json(self.destination.with_suffix('.json'), metadata, self.config['durable'], immutable=True)
        self.finalized += 1
        self.last_finalized = self.current_number
        self.finalized_samples += self.count
        self.finalized_bytes += self.destination.stat().st_size
        self.target_finalized += 1
        self.target_samples += self.count
        self.target_bytes += self.destination.stat().st_size

    def _discard_target(self):
        self.finish(discard=True)
        remove_pending_page(self.session, self.target, self.config['durable'])
        self.finalized -= self.target_finalized
        self.finalized_samples -= self.target_samples
        self.finalized_bytes -= self.target_bytes
        self.last_finalized = self.previous_last_finalized
        self.target_finalized = self.target_samples = self.target_bytes = 0

    def _switch(self, target, requested, actual, offset):
        if target.get('discard_previous') and self.target:
            self._discard_target()
        else:
            self.finish()
        if self.last_clock is not None and requested < self.last_clock:
            delay = self.last_clock-requested
            self.error(f'audio page boundary arrived {delay/1e6:.1f} ms after committed samples; samples preserved')
            self.pending_gaps.append(dict(reason='late_page_boundary', requested_clock_ns=requested, late_ns=delay))
        self.target = target
        self.previous_last_finalized = self.last_finalized
        self.target_finalized = self.target_samples = self.target_bytes = 0
        self._open(actual, offset)  # a captured page retains even an empty WAV

    def _write(self, data, stamp, offset):
        cursor, total = 0, len(data)//2
        while cursor < total:
            if self.writer is None:
                self._open(stamp+cursor*NS//self.rate, offset+cursor)
            count = min(total-cursor, self.limit-self.count)
            if self.count == 0:
                self.start_clock, self.start_offset = stamp+cursor*NS//self.rate, offset+cursor
            self.writer.writeframesraw(data[cursor*2:(cursor+count)*2])
            self.count += count
            self.written += count
            cursor += count
            if self.count == self.limit:
                self.finish()

    def block(self, stamp, offset, data):
        total = len(data)//2
        if len(data) % 2:
            raise ValueError('incomplete PCM sample')
        if offset != self.expected:
            gap = dict(reason='queue_overflow', lost_samples=max(0, offset-self.expected), clock_ns=stamp)
            if self.writer:
                self.gaps.append(gap)
            self.finish()
            self.pending_gaps.append(gap)
            self.error(f'audio sample discontinuity: expected {self.expected}, received {offset}')
        self.expected = offset+total
        cursor = 0
        end = stamp+total*NS//self.rate
        while self.boundaries and self.boundaries[0][0] <= end:
            boundary, target = self.boundaries.pop(0)
            cut = max(cursor, min(total, ((boundary-stamp)*self.rate+NS//2)//NS))
            self._write(data[cursor*2:cut*2], stamp+cursor*NS//self.rate, offset+cursor)
            self._switch(target, boundary, stamp+cut*NS//self.rate, offset+cut)
            cursor = cut
        self._write(data[cursor*2:], stamp+cursor*NS//self.rate, offset+cursor)
        self.last_clock = end
        if self.config['audio'].get('writer_delay_ms', 0):
            time.sleep(self.config['audio']['writer_delay_ms']/1000)

    def close(self, discard_pending=False):
        for stamp, target in self.boundaries:
            self._switch(target, stamp, max(stamp, self.last_clock or stamp), self.expected)
        self.boundaries.clear()
        if discard_pending and self.structured and self.target:
            self._discard_target()
        else:
            self.finish()


class AudioRecorder:
    def __init__(self, session, config, clock, simulate=False):
        self.session, self.config, self.clock, self.simulate = session, config, clock, simulate
        self.stop, self.ready, self.failed = threading.Event(), threading.Event(), threading.Event()
        self.commands = queue.Queue(maxsize=128)
        self.routing_target = None
        self.status = Status(session, 'audio', config)
        self.status.data.update(sample_rate_hz=config['audio']['sample_rate_hz'], channels=1, bits_per_sample=16,
                                device='simulation (silence)' if simulate else config['audio'].get('device') or 'system default',
                                simulated=simulate, integrated=True, process_id=os.getpid())
        self.thread = threading.Thread(target=self.run, name='page-audio-writer')

    def start(self):
        self.thread.start()
        if not self.ready.wait(20):
            raise RuntimeError('in-process audio did not start within 20 seconds')
        if self.failed.is_set():
            raise RuntimeError('in-process audio failed to start; inspect audio status')

    def boundary(self, target, stamp):
        self.commands.put_nowait((dict(target), stamp))
        self.routing_target = dict(target)

    def run(self):
        source = None
        writer = PageAudioWriter(self.session, self.config, self.clock, self.status.error)
        pending = deque()
        holdback = round(self.config['audio'].get('boundary_holdback_seconds', 1.0)*NS)
        peak = None
        stopped = False
        reported_overflows = 0
        def boundaries():
            while True:
                try:
                    target, stamp = self.commands.get_nowait()
                except queue.Empty:
                    break
                writer.boundary(target, stamp)
        try:
            source = SimulatedInput(self.config['audio'], self.clock) if self.simulate else NativeInput(self.config['audio'])
            self.status.data['state'] = 'recording'
            self.status.publish()
            self.ready.set()
            while True:
                boundaries()
                if self.stop.is_set() and not stopped:
                    source.stop()
                    stopped = True
                packet = source.read()
                if packet is False:
                    if not stopped:
                        raise RuntimeError('audio input ended unexpectedly')
                    break
                if packet is not None:
                    pending.append(packet)
                    values = array('h', packet[2])
                    maximum = max((abs(value) for value in values), default=0)
                    peak = max(-96.0, 20*math.log10(maximum/32768)) if maximum else -96.0
                while pending and (stopped or pending[0][0] <= self.clock.now_ns()-holdback):
                    boundaries()
                    writer.block(*pending.popleft())
                acquired, lost, overflows, device_errors = source.stats()
                if overflows > reported_overflows:
                    self.status.error(f'audio input queue overflow: {overflows-reported_overflows} blocks lost')
                    reported_overflows = overflows
                problem = source.error()
                if problem:
                    raise RuntimeError(problem)
                self.status.data.update(samples_acquired=acquired, bytes_acquired=acquired*2,
                                        samples_finalized=writer.finalized_samples, bytes_finalized=writer.finalized_bytes,
                                        segments_finalized=writer.finalized, elapsed_seconds=acquired/self.config['audio']['sample_rate_hz'],
                                        current_segment=writer.current_number if writer.writer else None, last_segment=writer.last_finalized,
                                        peak_dbfs=peak, lost_samples=lost, overflows=overflows, device_errors=device_errors,
                                        document_id=self.routing_target.get('document_id') if self.routing_target else None,
                                        page_id=self.routing_target.get('page_id') if self.routing_target else None)
                self.status.tick()
        except BaseException as error:
            self.status.error(error)
            self.failed.set()
        finally:
            self.ready.set()
            try:
                if source:
                    source.stop()
                    while True:
                        packet = source.read()
                        if packet is False:
                            break
                        if packet is not None:
                            pending.append(packet)
                boundaries()
                while pending:
                    writer.block(*pending.popleft())
                if source:
                    acquired, lost, overflows, device_errors = source.stats()
                    self.status.data.update(samples_acquired=acquired, bytes_acquired=acquired*2,
                                            lost_samples=lost, overflows=overflows, device_errors=device_errors,
                                            elapsed_seconds=acquired/self.config['audio']['sample_rate_hz'])
                    if acquired > writer.expected:
                        gap = dict(reason='queue_overflow_at_shutdown', lost_samples=acquired-writer.expected)
                        if writer.writer:
                            writer.gaps.append(gap)
                        self.status.error(f'audio trailing loss: {acquired-writer.expected} samples')
            except BaseException as error:
                self.status.error(error)
                self.failed.set()
            finally:
                try:
                    writer.close(discard_pending=True)
                except BaseException as error:
                    self.status.error(error)
                    self.failed.set()
                if source:
                    source.close()
            self.status.data.update(state='error' if self.failed.is_set() else 'stopped', current_segment=None,
                                    samples_finalized=writer.finalized_samples, bytes_finalized=writer.finalized_bytes,
                                    segments_finalized=writer.finalized, last_segment=writer.last_finalized)
            self.status.publish()

    def close(self):
        self.stop.set()
        self.thread.join()
