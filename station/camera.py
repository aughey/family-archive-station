"""Picamera2 acquisition, bounded frame queue, lossless PNG archival writer."""
from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import subprocess
import threading
import time
import zlib
from pathlib import Path

from .common import Status, jpeg_preview, latest, now, publish_new, temporary, write_json
from .focus import measure_focus

PNG_STRATEGIES = {"default":zlib.Z_DEFAULT_STRATEGY,"rle":zlib.Z_RLE,"huffman":zlib.Z_HUFFMAN_ONLY}


def native_encoder():
    name = "png-encode.exe" if os.name == "nt" else "png-encode"
    return Path(__file__).resolve().parent.parent/"target/release"/name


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
        options = dict(compress_level=c.get("png_compress_level", 1),
                       compress_type=PNG_STRATEGIES[c.get("png_strategy", "rle")])
    else:
        options = dict(quality=c.get("jpeg_quality", 95))
    temp = temporary(dest)
    with temp.open("xb") as output:
        if selected == "png" and c.get("png_encoder", "pillow") == "rust":
            command=[str(native_encoder()),"--width",str(image.width),"--height",str(image.height),
                     "--preset",c.get("png_preset","fast")]
            result=subprocess.run(command,input=image.tobytes(),stdout=output,stderr=subprocess.PIPE,timeout=30)
            if result.returncode:
                raise RuntimeError("native PNG encoder failed: "+result.stderr.decode(errors="replace")[-1500:])
        else:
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
    preview_q = queue.Queue(maxsize=1)
    lock = threading.Lock()
    preview_lock = threading.Lock()
    highest_preview_offered = 0
    metrics = dict(width=c["width"], height=c["height"], configured_fps=c["fps"],
                   observed_fps=0.0, frames_acquired=0, frames_finalized=0, frames_dropped=0,
                   cadence_missed=0, bytes_finalized=0, queue_depth=0, latest_image=None,
                   latest_sequence=None, last_acquisition_time=None, simulated=simulate,
                   archive_format=selected_format.upper(), pixel_format="RGB", bits_per_channel=8,
                   lossless=selected_format == "png", preview_format="JPEG", preview_sequence=None,
                   writer_workers=c.get("writer_workers", 3), png_strategy=c.get("png_strategy", "rle"),
                   png_encoder=c.get("png_encoder", "pillow"), png_preset=c.get("png_preset", "fast"),
                   preview_skipped=0, preview_errors=0, image_write_seconds_total=0.0,
                   preview_seconds_total=0.0, first_acquisition_time=None, startup_seconds=None,
                   focus_score=None, focus_sequence=None, focus_timestamp=None, focus_roi=None,
                   focus_method="laplacian_variance_rgb8_center_v1")
    errors = queue.Queue()
    fatal_errors = []
    acquired_done = threading.Event()
    writers_done = threading.Event()
    source = None
    workers = []
    preview_thread = None
    start = time.monotonic()
    failure = None

    def close_frame(image):
        if hasattr(image, "close"):
            image.close()

    def offer_preview(seq, name, image, at):
        nonlocal highest_preview_offered
        with preview_lock:
            if seq <= highest_preview_offered:
                with lock:
                    metrics["preview_skipped"] += 1
                return False
            highest_preview_offered = seq
            try:
                old = preview_q.get_nowait()
            except queue.Empty:
                pass
            else:
                close_frame(old[2])
                preview_q.task_done()
                with lock:
                    metrics["preview_skipped"] += 1
            preview_q.put_nowait((seq, name, image, at))
        return True

    def preview_writer():
        while not writers_done.is_set() or not preview_q.empty():
            try:
                seq, name, image, at = preview_q.get(timeout=.05)
            except queue.Empty:
                continue
            try:
                started = time.perf_counter()
                focus = measure_focus(image)
                if selected_format == "png":
                    monitor = config.get("monitor", {})
                    jpeg_preview(session/"monitor", image, config["durable"],
                                 monitor.get("preview_max_width", 1280), monitor.get("preview_jpeg_quality", 85),
                                 monitor.get("preview_resample", "bilinear"))
                else:
                    latest(session/"monitor", name, config["durable"], config.get("monitor", {}).get("preview_mode", "symlink"))
                with lock:
                    metrics["preview_sequence"] = seq
                    metrics.update(focus_score=focus["score"] if focus else None,
                                   focus_roi=focus["roi"] if focus else None,
                                   focus_sequence=seq, focus_timestamp=at)
                    metrics["preview_seconds_total"] += time.perf_counter() - started
            except Exception as error:
                with lock:
                    metrics["preview_errors"] += 1
                errors.put(f"preview publication failed: {error}")
            finally:
                close_frame(image)
                preview_q.task_done()

    def drain_errors():
        while True:
            try:
                status.error(errors.get_nowait())
            except queue.Empty:
                break

    def update_status():
        drain_errors()
        with lock:
            status.data.update(metrics, queue_depth=q.qsize(), preview_queue_depth=preview_q.qsize())
        status.tick()

    def writer():
        from PIL import Image
        try:
            while not acquired_done.is_set() or not q.empty():
                try:
                    seq, image, at, metadata = q.get(timeout=0.05)
                except queue.Empty:
                    continue
                transferred = False
                try:
                    if not isinstance(image, Image.Image):
                        image = Image.fromarray(image)
                    if c["writer_delay_ms"]:
                        time.sleep(c["writer_delay_ms"] / 1000)
                    name = f"{seq:06}.{'png' if selected_format == 'png' else 'jpg'}"
                    dest = session / "images" / name
                    write_started = time.perf_counter()
                    publish_image(image, dest, c, config["durable"])
                    # Preserve scalar and tuple acquisition metadata, no image data.
                    effective = {k: v for k, v in metadata.items() if isinstance(v, (str, int, float, bool, tuple, list))}
                    sidecar = dict(sequence=seq, filename=name, timestamp=at, width=c["width"],
                                   height=c["height"], camera="simulation" if simulate else "IMX477",
                                   format=selected_format.upper(), pixel_format="RGB", bits_per_channel=8,
                                   lossless=selected_format == "png", metadata=effective)
                    if selected_format == "png":
                        sidecar["png_encoder"] = c.get("png_encoder", "pillow")
                        if c.get("png_encoder", "pillow") == "rust":
                            sidecar["png_preset"] = c.get("png_preset", "fast")
                        else:
                            sidecar["png_compress_level"] = c.get("png_compress_level", 1)
                            sidecar["png_strategy"] = c.get("png_strategy", "rle")
                    else:
                        sidecar["jpeg_quality"] = c.get("jpeg_quality", 95)
                    write_json(dest.with_suffix(".json"), sidecar, config["durable"], immutable=True)
                    with lock:
                        metrics["frames_finalized"] += 1
                        metrics["bytes_finalized"] += dest.stat().st_size
                        metrics["image_write_seconds_total"] += time.perf_counter() - write_started
                        if seq > (metrics["latest_sequence"] or 0):
                            metrics["latest_image"] = name
                            metrics["latest_sequence"] = seq
                    transferred = offer_preview(seq, name, image, at)
                finally:
                    if not transferred:
                        close_frame(image)
                    q.task_done()
        except BaseException as exc:
            with lock:
                fatal_errors.append(str(exc))
            stop.set()

    try:
        if not (0 < c["fps"] <= 10 and c["queue_frames"] > 0 and 1 <= c.get("jpeg_quality", 95) <= 100):
            raise ValueError("invalid camera cadence, quality or queue size")
        if not isinstance(c.get("png_compress_level", 1), int) or not 0 <= c.get("png_compress_level", 1) <= 9:
            raise ValueError("PNG compression level must be an integer from 0 to 9")
        if not isinstance(c.get("writer_workers", 3), int) or not 1 <= c.get("writer_workers", 3) <= 4:
            raise ValueError("writer_workers must be an integer from 1 to 4")
        if c.get("png_strategy", "rle") not in PNG_STRATEGIES:
            raise ValueError("PNG strategy must be default, rle or huffman")
        if c.get("png_encoder", "pillow") not in ("pillow","rust") or c.get("png_preset", "fast") not in ("fast","fastest"):
            raise ValueError("invalid PNG encoder or preset")
        if selected_format == "png" and c.get("png_encoder", "pillow") == "rust" and not native_encoder().is_file():
            raise RuntimeError("build the native encoder: cargo build --release --locked -p png-encode")
        source = SimulatedCamera(c) if simulate else PiCamera(c)
        # Resume numbering past both complete files and crash remnants.
        existing = [int(p.name.lstrip(".").split(".")[0]) for p in (session / "images").iterdir()
                    if p.name.lstrip(".").split(".")[0].isdigit()]
        sequence = max(existing, default=0)
        preview_thread = threading.Thread(target=preview_writer, name="preview-writer")
        preview_thread.start()
        for index in range(c.get("writer_workers", 3)):
            worker = threading.Thread(target=writer, name=f"image-writer-{index+1}")
            worker.start()
            workers.append(worker)
        due = time.monotonic()
        period = 1 / c["fps"]
        first_frame = True
        while not stop.is_set():
            elapsed = time.monotonic() - start
            if (duration is not None and elapsed >= duration) or (max_frames and metrics["frames_acquired"] >= max_frames):
                break
            if time.monotonic() >= due:
                image, at, metadata = source.capture()
                if first_frame:
                    due = time.monotonic()
                    with lock:
                        metrics["first_acquisition_time"] = at
                        metrics["startup_seconds"] = due - start
                    status.data["state"] = "recording"
                    first_frame = False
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
            update_status()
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
        while any(worker.is_alive() for worker in workers):
            for worker in workers:
                worker.join(timeout=.02)
            update_status()
        writers_done.set()
        while preview_thread and preview_thread.is_alive():
            preview_thread.join(timeout=.05)
            update_status()
        drain_errors()
        if fatal_errors:
            failure = RuntimeError(fatal_errors[0])
        # A failed writer may leave acquired frames unfinalized. Report all of them.
        if failure:
            status.error(failure)
            with lock:
                metrics["frames_dropped"] = metrics["frames_acquired"] - metrics["frames_finalized"]
        with lock:
            status.data.update(metrics, queue_depth=q.qsize(), elapsed_seconds=time.monotonic()-start)
        try:
            import resource
            status.data["peak_rss_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
            status.data["peak_encoder_rss_bytes"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024
        except ImportError:
            pass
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
