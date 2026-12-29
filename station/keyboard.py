"""Linux keyboard button capture, independent of stdin and console login."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import select
import signal
import struct
import time

from .common import Status, now, sync_dir

# Linux input_event uses native longs (32-bit and 64-bit kernels differ).
EVENT = struct.Struct("@llHHi")
DEFAULT_CODES = [79, 80, 81, 75, 76, 77, 71, 72, 73, 82, 96]
DEFAULT_LABELS = [str(i) for i in range(1, 10)] + ["0", "Enter"]


def validate(config):
    codes = config.get("key_codes", DEFAULT_CODES)
    if not isinstance(codes, list) or not codes or any(type(c) is not int or not 1 <= c <= 767 for c in codes) or len(set(codes)) != len(codes):
        raise ValueError("keyboard.key_codes must contain distinct Linux key codes (1–767)")
    labels = config.get("labels", DEFAULT_LABELS if codes == DEFAULT_CODES else [str(c) for c in codes])
    if not isinstance(labels, list) or len(labels) != len(codes) or any(not isinstance(s, str) for s in labels):
        raise ValueError("keyboard.labels must match keyboard.key_codes")
    if config.get("device") is not None and not isinstance(config["device"], str):
        raise ValueError("keyboard.device must be a device path or null")


def device_path(config):
    if config.get("device"):
        return Path(config["device"])
    candidates = sorted(Path("/dev/input/by-id").glob("*-event-kbd"))
    if len(candidates) != 1:
        raise RuntimeError(f"found {len(candidates)} keyboards; set keyboard.device to a /dev/input/by-id/*-event-kbd path")
    return candidates[0]


class KeyboardDevice:
    def __init__(self, config):
        import fcntl
        self.path = device_path(config)
        self.fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            bits = bytearray(96)
            fcntl.ioctl(self.fd, 0x80004521 | (len(bits) << 16), bits)  # EVIOCGBIT(EV_KEY)
            if any(not bits[c // 8] & (1 << (c % 8)) for c in config.get("key_codes", DEFAULT_CODES)):
                raise RuntimeError(f"{self.path} does not support all configured keypad keys")
            # EVIOCGRAB: keep button presses away from getty and desktop apps.
            fcntl.ioctl(self.fd, 0x40044590, 1)
        except BaseException:
            os.close(self.fd)
            raise

    def active(self, codes):
        import fcntl
        bits = bytearray(96)
        fcntl.ioctl(self.fd, 0x80004518 | (len(bits) << 16), bits)
        return [bool(bits[c // 8] & (1 << (c % 8))) for c in codes]

    def set_clock(self, clock_id):
        import fcntl
        fcntl.ioctl(self.fd, 0x400445a0, struct.pack('@i', clock_id))  # EVIOCSCLOCKID

    def close(self):
        os.close(self.fd)  # releases the exclusive grab, including on failure


class Events:
    def __init__(self, output, status, codes, initial, durable):
        self.output, self.status, self.codes, self.durable = output, status, codes, durable
        status.data.update(initial_states=list(initial), buttons=list(initial), press_counts=[0]*len(codes),
                           release_counts=[0]*len(codes), event_count=0, last_transition_time=None)

    def accept(self, kind, code, value, timestamp, clock_ns=None):
        if kind == 0 and code == 3:  # SYN_DROPPED: missing transitions cannot be recovered
            raise RuntimeError("keyboard input overflow (SYN_DROPPED); button history has a gap")
        if kind != 1 or code not in self.codes or value not in (0, 1):
            return  # ignore autorepeat (2), other keys and synchronization events
        index = self.codes.index(code)
        d = self.status.data
        if d["buttons"][index] == bool(value):
            return
        event = dict(sequence=d["event_count"]+1, timestamp=timestamp, button=index+1,
                     event="pressed" if value else "released", key_code=code, source="keyboard")
        event["label"] = d.get("labels", [str(c) for c in self.codes])[index]
        if clock_ns is not None:
            event.update(clock_id="CLOCK_BOOTTIME", clock_ns=clock_ns)
        line = (json.dumps(event)+"\n").encode()
        self.output.write(line)
        self.output.flush()
        if self.durable:
            os.fsync(self.output.fileno())
        d["buttons"][index] = bool(value)
        d["press_counts" if value else "release_counts"][index] += 1
        d.update(event_count=event["sequence"], last_transition_time=timestamp, most_recent_event=event,
                 bytes_finalized=d["bytes_finalized"]+len(line))
        return event


class KeyboardRecorder:
    """Input adapter owned by the camera process; callbacks use the capture clock."""
    def __init__(self, session, config, clock, callback=None, simulate=False):
        import threading
        self.session, self.config, self.clock = session, config, clock
        self.callback, self.simulate = callback, simulate
        self.stop = threading.Event()
        self.failed = threading.Event()
        self.thread = None
        self.status = Status(session, 'keyboard', config)
        keyboard = config['keyboard']
        validate(keyboard)
        self.codes = keyboard.get('key_codes', DEFAULT_CODES)
        self.status.data.update(source='keyboard', simulated=simulate, integrated=True, process_id=os.getpid(),
                                key_codes=self.codes, labels=keyboard.get('labels', DEFAULT_LABELS))

    def start(self):
        import threading
        self.thread = threading.Thread(target=self.run, name='keyboard-input')
        self.thread.start()

    def run(self):
        device = None
        try:
            if not self.simulate:
                device = KeyboardDevice(self.config['keyboard'])
                device.set_clock(self.clock.clock_id)
                self.status.data['device'] = str(device.path)
            initial = device.active(self.codes) if device else [False]*len(self.codes)
            with (self.session/'keyboard/events.jsonl').open('xb') as output:
                sync_dir(self.session/'keyboard', self.config['durable'])
                recorder = Events(output, self.status, self.codes, initial, self.config['durable'])
                self.status.data['state'] = 'recording'
                self.status.publish()
                step, due = 0, time.monotonic()+.25
                simulation_start = self.clock.now_ns()
                actions = self.config['keyboard'].get('simulation_actions')
                if actions is None and self.config.get('documents', {}).get('enabled', False):
                    actions = []
                    for at, code in ((.75,82), (1.75,79), (2.75,80), (3.75,82), (4.75,79)):
                        actions.extend([dict(at=at, code=code, value=1), dict(at=at+.04, code=code, value=0)])
                action_index = 0
                while not self.stop.is_set():
                    batch = []
                    if device and select.select([device.fd], [], [], .025)[0]:
                        data = os.read(device.fd, EVENT.size*64)
                        if not data or len(data) % EVENT.size:
                            raise RuntimeError('keyboard disconnected or incomplete input event')
                        for sec, usec, kind, code, value in EVENT.iter_unpack(data):
                            batch.append((kind, code, value, sec*1_000_000_000+usec*1000))
                    elif not device:
                        self.stop.wait(.01)
                        if actions is not None:
                            while action_index < len(actions) and self.clock.now_ns() >= simulation_start+round(actions[action_index]['at']*1e9):
                                action = actions[action_index]
                                batch.append((1, action['code'], action['value'], simulation_start+round(action['at']*1e9)))
                                action_index += 1
                        elif time.monotonic() >= due:
                            batch.append((1, self.codes[(step//2) % len(self.codes)], 1 if step % 2 == 0 else 0, self.clock.now_ns()))
                            step += 1
                            due += .25
                    for kind, code, value, stamp in batch:
                        event = recorder.accept(kind, code, value, self.clock.utc(stamp), stamp)
                        if event and self.callback:
                            self.callback(event, stamp)
                    self.status.tick()
        except BaseException as error:
            self.status.error(error)
            self.failed.set()
        finally:
            if device:
                device.close()
            self.status.data['state'] = 'error' if self.failed.is_set() else 'stopped'
            self.status.publish()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join()


def main():
    """Compatibility entry point; normal sessions own this adapter in camera."""
    from .burst import CaptureClock
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--session", type=Path, required=True)
    p.add_argument("--simulate", action="store_true")
    args = p.parse_args()
    config = json.loads((args.session/"config.json").read_text())
    recorder = KeyboardRecorder(args.session, config, CaptureClock(), simulate=args.simulate)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: recorder.stop.set())
    recorder.start()
    recorder.thread.join()
    if recorder.failed.is_set():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
