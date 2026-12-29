"""Picamera2 acquisition, bounded frame queue, lossless PNG archival writer."""
from __future__ import annotations

import argparse
import json
import queue
import signal
import threading
import time
from pathlib import Path

from .common import Status, jpeg_preview, latest, now, publish_new, temporary, write_json


def archive_format(c):
    selected = str(c.get("format", "png")).lower()
    if selected not in ("png", "jpeg"):
        raise ValueError("camera.format must be png or jpeg")
    return selected


def publish_image(image, dest: Path, c, durable=False):
    """Encode original RGB pixels directly, never through a JPEG intermediate."""
    selected = archive_format(c)
    if image.mode != "RGB":
        raise ValueError("camera source must supply RGB pixels")
    if selected == "png":
        options = dict(compress_level=c.get("png_compress_level", 1))
    else:
        options = dict(quality=c.get("jpeg_quality", 95))
    temp = temporary(dest)
    with temp.open("xb") as output:
        image.save(output, format=selected.upper(), **options)
        output.flush()
    publish_new(temp, dest, durable)


class SimulatedCamera:
    def __init__(self, config):
        self.size = (config["width"], config["height"])

    def capture(self):
        from PIL import Image, ImageDraw
        at = now()
        image = Image.new("RGB", self.size, "#dce4e2")
        draw = ImageDraw.Draw(image)
        draw.rectangle((self.size[0]//6, self.size[1]//10, self.size[0]*5//6, self.size[1]*9//10), fill="#fff9e8")
        draw.text((self.size[0]//5, self.size[1]//5), f"SIMULATED DOCUMENT\n{at}", fill="#152f3e")
        return image, at, {"simulated": True}

    def close(self):
        pass


class PiCamera:
    def __init__(self, config):
        from picamera2 import Picamera2
        self.camera = Picamera2(config["index"])
        # Picamera2's BGR888 yields RGB byte order for Pillow. queue=False
        # prevents a prior cached request from being returned as a fresh frame.
        setup = self.camera.create_still_configuration(
            main={"size": (config["width"], config["height"]), "format": "BGR888"},
            buffer_count=4, queue=False)
        self.camera.configure(setup)
        self.camera.set_controls(config["controls"])
        self.camera.start()

    def capture(self):
        request = self.camera.capture_request()
        at = now()  # handoff timestamp, before copying or encoding
        try:
            metadata = request.get_metadata()
            # Picamera2 make_array returns an owned contiguous copy. Do not copy
            # that full-resolution array a second time in the acquisition loop.
            array = request.make_array("main")
        finally:
            request.release()
        return array, at, metadata

    def close(self):
        self.camera.stop()
        self.camera.close()


def run(session: Path, simulate=False, duration=None, max_frames=None):
    config = json.loads((session / "config.json").read_text())
    c = config["camera"]
    selected_format = archive_format(c)
    status = Status(session, "camera", config)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    q = queue.Queue(maxsize=c["queue_frames"])
    lock = threading.Lock()
    metrics = dict(width=c["width"], height=c["height"], configured_fps=c["fps"],
                   observed_fps=0.0, frames_acquired=0, frames_finalized=0, frames_dropped=0,
                   cadence_missed=0, bytes_finalized=0, queue_depth=0, latest_image=None,
                   latest_sequence=None, last_acquisition_time=None, simulated=simulate,
                   archive_format=selected_format.upper(), pixel_format="RGB", bits_per_channel=8,
                   lossless=selected_format == "png", preview_format="JPEG", preview_sequence=None)
    errors = queue.Queue()
    worker_failed = threading.Event()
    acquired_done = threading.Event()
    source = None
    worker = None
    start = time.monotonic()
    failure = None

    def writer():
        from PIL import Image
        try:
            while not acquired_done.is_set() or not q.empty():
                try:
                    seq, image, at, metadata = q.get(timeout=0.05)
                except queue.Empty:
                    continue
                try:
                    if not isinstance(image, Image.Image):
                        image = Image.fromarray(image)
                    if c["writer_delay_ms"]:
                        time.sleep(c["writer_delay_ms"] / 1000)
                    name = f"{seq:06}.{'png' if selected_format == 'png' else 'jpg'}"
                    dest = session / "images" / name
                    publish_image(image, dest, c, config["durable"])
                    # Preserve scalar and tuple acquisition metadata, no image data.
                    effective = {k: v for k, v in metadata.items() if isinstance(v, (str, int, float, bool, tuple, list))}
                    sidecar = dict(sequence=seq, filename=name, timestamp=at, width=c["width"],
                                   height=c["height"], camera="simulation" if simulate else "IMX477",
                                   format=selected_format.upper(), pixel_format="RGB", bits_per_channel=8,
                                   lossless=selected_format == "png", metadata=effective)
                    if selected_format == "png":
                        sidecar["png_compress_level"] = c.get("png_compress_level", 1)
                    else:
                        sidecar["jpeg_quality"] = c.get("jpeg_quality", 95)
                    write_json(dest.with_suffix(".json"), sidecar, config["durable"], immutable=True)
                    with lock:
                        metrics["frames_finalized"] += 1
                        metrics["bytes_finalized"] += dest.stat().st_size
                        metrics["latest_image"] = name
                        metrics["latest_sequence"] = seq
                    if selected_format == "png":
                        monitor = config.get("monitor", {})
                        jpeg_preview(session/"monitor", image, config["durable"],
                                     monitor.get("preview_max_width", 1600), monitor.get("preview_jpeg_quality", 85))
                    else:
                        latest(session / "monitor", name, config["durable"], config.get("monitor", {}).get("preview_mode", "symlink"))
                    with lock:
                        metrics["preview_sequence"] = seq
                finally:
                    if hasattr(image, "close"):
                        image.close()
                    q.task_done()
        except BaseException as exc:
            errors.put(str(exc))
            worker_failed.set()
            stop.set()

    try:
        if not (0 < c["fps"] <= 10 and c["queue_frames"] > 0 and 1 <= c.get("jpeg_quality", 95) <= 100):
            raise ValueError("invalid camera cadence, quality or queue size")
        if not isinstance(c.get("png_compress_level", 1), int) or not 0 <= c.get("png_compress_level", 1) <= 9:
            raise ValueError("PNG compression level must be an integer from 0 to 9")
        source = SimulatedCamera(c) if simulate else PiCamera(c)
        # Resume numbering past both complete files and crash remnants.
        existing = [int(p.name.lstrip(".").split(".")[0]) for p in (session / "images").iterdir()
                    if p.name.lstrip(".").split(".")[0].isdigit()]
        sequence = max(existing, default=0)
        status.data["state"] = "recording"
        worker = threading.Thread(target=writer, name="image-writer")
        worker.start()
        due = time.monotonic()
        period = 1 / c["fps"]
        while not stop.is_set():
            elapsed = time.monotonic() - start
            if (duration is not None and elapsed >= duration) or (max_frames and metrics["frames_acquired"] >= max_frames):
                break
            if time.monotonic() >= due:
                image, at, metadata = source.capture()
                sequence += 1
                with lock:
                    metrics["frames_acquired"] += 1
                    metrics["last_acquisition_time"] = at
                    metrics["observed_fps"] = metrics["frames_acquired"] / max(time.monotonic() - start, .001)
                try:
                    q.put_nowait((sequence, image, at, metadata))
                except queue.Full:
                    if hasattr(image, "close"):
                        image.close()
                    with lock:
                        metrics["frames_dropped"] += 1
                    status.error(f"camera queue full; dropped sequence {sequence} acquired {at}")
                due += period
                if time.monotonic() > due + period:
                    skipped = int((time.monotonic() - due) / period)
                    with lock:
                        metrics["cadence_missed"] += skipped
                    status.error(f"camera cadence missed {skipped} scheduled captures")
                    due += skipped * period
            with lock:
                status.data.update(metrics, queue_depth=q.qsize())
            status.tick()
            stop.wait(min(.02, max(0, due - time.monotonic())))
    except BaseException as exc:
        failure = exc
    finally:
        acquired_done.set()
        status.data["state"] = "stopping"
        status.publish()
        if source:
            try:
                source.close()
            except Exception as exc:
                failure = failure or exc
        while worker and worker.is_alive():
            worker.join(timeout=.05)
            with lock:
                status.data.update(metrics, queue_depth=q.qsize())
            status.tick()
        if worker_failed.is_set():
            failure = RuntimeError(errors.get())
        # A failed writer may leave acquired frames unfinalized. Report all of them.
        if failure:
            status.error(failure)
            with lock:
                metrics["frames_dropped"] = metrics["frames_acquired"] - metrics["frames_finalized"]
        with lock:
            status.data.update(metrics, queue_depth=q.qsize(), elapsed_seconds=time.monotonic()-start)
        status.data["state"] = "error" if failure else "stopped"
        status.publish()
    if failure:
        raise failure


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--session", type=Path, required=True)
    p.add_argument("--simulate", action="store_true")
    p.add_argument("--duration", type=float)
    p.add_argument("--max-frames", type=int)
    args = p.parse_args()
    run(args.session, args.simulate, args.duration, args.max_frames)


if __name__ == "__main__":
    main()
