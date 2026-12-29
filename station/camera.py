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
from .burst import BurstBuffer, CaptureClock
from .keyboard import KeyboardRecorder
from .audio import AudioRecorder
from .documents import DocumentSession

PNG_STRATEGIES = {"default":zlib.Z_DEFAULT_STRATEGY,"rle":zlib.Z_RLE,"huffman":zlib.Z_HUFFMAN_ONLY}


def rotate_capture(image, degrees):
    """Lossless pixel transpose; metadata angles are clockwise."""
    from PIL import Image
    operations = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
                  270: Image.Transpose.ROTATE_90}
    return image.transpose(operations[degrees]) if degrees else image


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
    def __init__(self, config, monitor=None):
        self.size = (config["width"], config["height"])
        self.monitor = monitor or {}

    def capture_live(self, archive):
        from PIL import Image
        width = min(self.size[0], self.monitor.get("preview_width", 960))
        height = max(2, round(width*self.size[1]/self.size[0]))
        small = SimulatedCamera(dict(width=width, height=height))
        preview, at, metadata = small.capture()
        original = self.capture()[0] if archive else None
        focus = measure_focus(preview)
        if focus:
            focus["roi"] = dict(x=int(focus["roi"]["x"]*self.size[0]/width),
                                y=int(focus["roi"]["y"]*self.size[1]/height),
                                width=int(focus["roi"]["width"]*self.size[0]/width),
                                height=int(focus["roi"]["height"]*self.size[1]/height))
        return original, preview, at, metadata, focus

    def capture(self):
        from PIL import Image, ImageDraw
        stamp = CaptureClock().now_ns()
        at = now()
        image = Image.new("RGB", self.size, "#dce4e2")
        draw = ImageDraw.Draw(image)
        draw.rectangle((self.size[0]//6, self.size[1]//10, self.size[0]*5//6, self.size[1]*9//10), fill="#fff9e8")
        draw.text((self.size[0]//5, self.size[1]//5), f"SIMULATED DOCUMENT\n{at}", fill="#152f3e")
        return image, at, {"simulated": True, "SensorTimestamp": stamp}

    def close(self):
        pass


class PiCamera:
    def __init__(self, config, monitor=None):
        from picamera2 import Picamera2
        self.config = config
        self.monitor = monitor or {}
        self.camera = Picamera2(config["index"])
        # Picamera2's BGR888 yields RGB byte order for Pillow. queue=False
        # prevents a prior cached request from being returned as a fresh frame.
        live = self.monitor.get("live_preview", False)
        width = min(config["width"], self.monitor.get("preview_width", 960)) // 32 * 32
        height = max(2, round(width*config["height"]/config["width"]) // 2 * 2)
        self.preview_size = (width, height)
        # Preview-only skips archival encoding; it never changes capture size.
        main_size = (config["width"], config["height"])
        setup = self.camera.create_still_configuration(
            main={"size": main_size, "format": "BGR888"},
            lores={"size": self.preview_size, "format": "YUV420"} if live else None,
            buffer_count=4, queue=False)
        self.camera.configure(setup)
        controls = dict(config["controls"])
        if live:
            controls["FrameRate"] = max(self.monitor.get("preview_fps", 8), config["fps"])
        self.camera.set_controls(controls)
        self.camera.start()

    def capture_live(self, archive):
        from PIL import Image
        from picamera2 import MappedArray
        request = self.camera.capture_request()
        at = now()
        try:
            metadata = request.get_metadata()
            # Only copy full-resolution pixels when an archive image is due.
            original = request.make_array("main") if archive else None
            yuv = request.make_array("lores")
            width, height = self.preview_size
            # Planar YUV420 -> small RGB image; Pillow handles colour conversion.
            flat = yuv.reshape(-1)
            y = Image.fromarray(flat[:width*height].reshape(height, width))
            u = Image.fromarray(flat[width*height:width*height*5//4].reshape(height//2, width//2))
            v = Image.fromarray(flat[width*height*5//4:width*height*3//2].reshape(height//2, width//2))
            # create_still_configuration uses full-range sYCC, matching Pillow.
            preview = Image.merge("YCbCr", (y, u.resize((width,height)), v.resize((width,height)))).convert("RGB")
            # Focus still uses a native pixel crop, avoiding a full-frame copy.
            with MappedArray(request, "main") as mapped:
                h, w = mapped.array.shape[:2]
                cw, ch = min(512,w), min(512,h)
                x, top = (w-cw)//2, (h-ch)//2
                crop = Image.fromarray(mapped.array[top:top+ch, x:x+cw].copy())
            try:
                focus = measure_focus(crop)
                if focus:
                    scale_x = self.config["width"]/w
                    scale_y = self.config["height"]/h
                    focus["roi"] = dict(x=round(x*scale_x), y=round(top*scale_y),
                                        width=round(cw*scale_x), height=round(ch*scale_y))
            finally:
                crop.close()
        finally:
            request.release()
        return original, preview, at, metadata, focus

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
    monitor = config.get("monitor", {})
    live = monitor.get("live_preview", False)
    preview_only = c.get("preview_only", False)
    triggered = c.get("capture_mode", "continuous") == "triggered"
    structured = config.get("documents", {}).get("enabled", False) and triggered
    c["document_workflow"] = structured
    clock = CaptureClock()
    selected_format = archive_format(c)
    status = Status(session, "camera", config)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    queue_frames = max(1, c.get("burst_buffer_bytes", 512*1024*1024)//(c["width"]*c["height"]*3)) if triggered else c["queue_frames"]
    q = queue.Queue(maxsize=max(queue_frames, 320) if triggered else queue_frames)
    trigger_queue = queue.Queue(maxsize=64)
    bursts = None
    keyboard = None
    audio = None
    documents = None
    preview_q = queue.Queue(maxsize=1)
    lock = threading.Lock()
    preview_lock = threading.Lock()
    highest_preview_offered = 0
    metrics = dict(width=c["width"], height=c["height"], configured_fps=monitor.get("preview_fps", 8) if triggered else c["fps"],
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
                   focus_method="laplacian_variance_rgb8_center_v1",
                   live_preview=live, preview_only=preview_only, capture_mode=c.get("capture_mode", "continuous"), process_id=os.getpid(),
                   pre_trigger_seconds=c.get("pre_trigger_seconds", .5), post_trigger_seconds=c.get("post_trigger_seconds", .5),
                   preview_fps=monitor.get("preview_fps", 8) if live else c["fps"],
                   preview_timestamp=None, preview_frames=0,
                   focus_pixel_source="preview" if simulate else "original")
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

    def offer_preview(seq, name, image, at, focus=None):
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
            preview_q.put_nowait((seq, name, image, at, focus))
        return True

    def preview_writer():
        while not writers_done.is_set() or not preview_q.empty():
            try:
                seq, name, image, at, focus = preview_q.get(timeout=.05)
            except queue.Empty:
                continue
            try:
                started = time.perf_counter()
                focus = focus or measure_focus(image)
                if live:
                    jpeg_preview(Path(monitor["live_preview_directory"]), image, False,
                                 monitor.get("preview_width", 960), monitor.get("preview_jpeg_quality", 80), "bilinear")
                elif selected_format == "png":
                    jpeg_preview(session/"monitor", image, config["durable"],
                                 monitor.get("preview_max_width", 1280), monitor.get("preview_jpeg_quality", 85),
                                 monitor.get("preview_resample", "bilinear"))
                else:
                    latest(session/"monitor", name, config["durable"], config.get("monitor", {}).get("preview_mode", "symlink"))
                with lock:
                    metrics["preview_sequence"] = seq
                    metrics["preview_timestamp"] = at
                    metrics["preview_frames"] += 1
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

    def drain_input():
        while True:
            try:
                event, stamp, target = trigger_queue.get_nowait()
            except queue.Empty:
                break
            bursts.trigger(event, stamp, target)
        if audio and audio.failed.is_set():
            raise RuntimeError("integrated audio failed; inspect audio status")
        if keyboard and keyboard.failed.is_set():
            raise RuntimeError("integrated keyboard input failed; inspect keyboard status")

    def update_status():
        drain_errors()
        if bursts:
            with lock:
                metrics.update(bursts.metrics())
        if documents:
            metrics.update(documents.metrics())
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
                    elif bursts:
                        image = image.copy()
                    target = metadata.get("_capture_target")
                    rotation = target.get("rotation_degrees", 0) if target else 0
                    if rotation:
                        rotated = rotate_capture(image, rotation)
                        image.close()
                        image = rotated
                    if c["writer_delay_ms"]:
                        time.sleep(c["writer_delay_ms"] / 1000)
                    name = f"{seq:06}.{'png' if selected_format == 'png' else 'jpg'}"
                    dest = session/target["directory"]/"images"/name if target else session/"images"/name
                    stored_name = dest.relative_to(session).as_posix() if target else name
                    write_started = time.perf_counter()
                    publish_image(image, dest, c, config["durable"])
                    # Preserve scalar and tuple acquisition metadata, no image data.
                    effective = {k: v for k, v in metadata.items() if isinstance(v, (str, int, float, bool, tuple, list))}
                    sidecar = dict(sequence=seq, filename=name, timestamp=at, width=image.width,
                                   height=image.height, camera="simulation" if simulate else "IMX477",
                                   format=selected_format.upper(), pixel_format="RGB", bits_per_channel=8,
                                   lossless=selected_format == "png", metadata=effective)
                    if target:
                        sidecar.update(document_id=target["document_id"], page_id=target["page_id"],
                                       orientation=target["orientation"], rotation_degrees=rotation,
                                       source_width=c["width"], source_height=c["height"])
                        thumbnail = image.copy()
                        try:
                            thumbnail.thumbnail((1280, 1280), Image.Resampling.BILINEAR)
                            preview_dest = session/target["directory"]/"previews"/f"{seq:06}.jpg"
                            publish_image(thumbnail, preview_dest, dict(format="jpeg", jpeg_quality=85), config["durable"])
                            preview_path = preview_dest.relative_to(session).as_posix()
                            sidecar["preview_file"] = preview_path
                            write_json(preview_dest.with_suffix(".json"), dict(sequence=seq, filename=preview_dest.name,
                                       timestamp=at, width=thumbnail.width, height=thumbnail.height, format="JPEG",
                                       source=stored_name, document_id=target["document_id"], page_id=target["page_id"],
                                       rotation_degrees=rotation), config["durable"], immutable=True)
                        finally:
                            thumbnail.close()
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
                            metrics["latest_image"] = stored_name
                            metrics["latest_sequence"] = seq
                    if bursts:
                        bursts.saved(seq, stored_name, target)
                    if not live:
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
        if triggered:
            from .burst import validate as validate_burst
            validate_burst(c, config.get("keyboard", {}), monitor)
            def enqueue(frame):
                try:
                    q.put_nowait((frame.sequence, frame.pixels, frame.timestamp, frame.metadata))
                    return True
                except queue.Full:
                    return False
            bursts = BurstBuffer(session, config, clock, enqueue, errors.put)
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
        if not preview_only and selected_format == "png" and c.get("png_encoder", "pillow") == "rust" and not native_encoder().is_file():
            raise RuntimeError("build the native encoder: cargo build --release --locked -p png-encode")
        if config.get("integrated_audio", False):
            audio = AudioRecorder(session, config, clock, config.get("simulation", {}).get("audio", simulate))
            audio.start()
        if structured:
            if audio is None:
                raise ValueError("document workflow requires integrated audio")
            documents = DocumentSession(session, config, clock, audio.boundary, errors.put,
                                        lambda event, stamp, target: trigger_queue.put_nowait((event, stamp, target)))
        if live:
            source_monitor = dict(monitor, preview_only=preview_only)
            source = SimulatedCamera(c, source_monitor) if simulate else PiCamera(c, source_monitor)
        else:
            source = SimulatedCamera(c) if simulate else PiCamera(c)
        if config.get("keyboard", {}).get("enabled", False):
            def on_key(event, stamp):
                if documents:
                    documents.handle(event, stamp)
                elif triggered and event["key_code"] == 96 and event["event"] == "pressed":
                    trigger_queue.put_nowait((event, stamp, None))
            keyboard = KeyboardRecorder(session, config, clock, on_key if triggered else None,
                                        config.get("simulation", {}).get("keyboard", simulate))
            keyboard.start()
        # Resume numbering past both complete files and crash remnants.
        existing = [int(p.name.lstrip(".").split(".")[0]) for p in (session / "images").glob("*")
                    if p.name.lstrip(".").split(".")[0].isdigit()]
        sequence = max(existing, default=0)
        preview_thread = threading.Thread(target=preview_writer, name="preview-writer")
        preview_thread.start()
        for index in range(0 if preview_only else c.get("writer_workers", 3)):
            worker = threading.Thread(target=writer, name=f"image-writer-{index+1}")
            worker.start()
            workers.append(worker)
        due = time.monotonic()
        period = 1 / max(c["fps"], monitor.get("preview_fps", 8)) if live else 1 / c["fps"]
        archive_due = due
        preview_sequence = 0
        first_frame = True
        while not stop.is_set():
            drain_input()
            elapsed = time.monotonic() - start
            if (duration is not None and elapsed >= duration) or (max_frames and (preview_sequence if preview_only else metrics["frames_acquired"]) >= max_frames):
                break
            if time.monotonic() >= due:
                save = triggered or (not preview_only and (not live or time.monotonic() >= archive_due))
                if live:
                    image, preview, at, metadata, focus = source.capture_live(save)
                    preview_sequence += 1
                    offer_preview(preview_sequence, None, preview, at, focus)
                else:
                    image, at, metadata = source.capture()
                if first_frame:
                    due = time.monotonic()
                    with lock:
                        metrics["first_acquisition_time"] = at
                        metrics["startup_seconds"] = due - start
                    status.data["state"] = "recording"
                    first_frame = False
                if save:
                    archive_due = time.monotonic() + 1/c["fps"]
                    sequence += 1
                    if triggered:
                        stamp = metadata.get("SensorTimestamp")
                        if not isinstance(stamp, int):
                            raise RuntimeError("triggered capture requires camera SensorTimestamp metadata")
                        at = clock.utc(stamp)
                        metadata = dict(metadata, capture_clock_id="CLOCK_BOOTTIME", capture_clock_ns=stamp)
                    with lock:
                        metrics["frames_acquired"] += 1
                        metrics["last_acquisition_time"] = at
                        metrics["observed_fps"] = metrics["frames_acquired"] / max(time.monotonic() - start, .001)
                    if triggered:
                        bursts.add(sequence, stamp, at, image, metadata)
                    else:
                        try:
                            q.put_nowait((sequence, image, at, metadata))
                        except queue.Full:
                            if hasattr(image, "close"):
                                image.close()
                            with lock:
                                metrics["frames_dropped"] += 1
                            status.error(f"camera queue full; dropped sequence {sequence} acquired {at}")
                drain_input()
                due += period
                if time.monotonic() > due + period:
                    skipped = int((time.monotonic() - due) / period)
                    with lock:
                        metrics["cadence_missed"] += skipped
                    if not live:
                        status.error(f"camera cadence missed {skipped} scheduled captures")
                    due += skipped * period
            update_status()
            stop.wait(min(.02, max(0, due - time.monotonic())))
    except BaseException as exc:
        failure = exc
    finally:
        if keyboard:
            keyboard.close()
        if audio:
            audio.close()
            if audio.failed.is_set():
                failure = failure or RuntimeError("integrated audio failed")
        if documents:
            try:
                documents.close(clock.now_ns())
            except Exception as error:
                failure = failure or error
        if bursts:
            # Preserve trigger presses received immediately before shutdown.
            try:
                while not trigger_queue.empty():
                    event, stamp, target = trigger_queue.get_nowait()
                    bursts.trigger(event, stamp, target)
                bursts.finish_collection()
            except Exception as error:
                failure = failure or error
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
        if bursts:
            try:
                bursts.close()
            except Exception as error:
                failure = failure or error
            metrics.update(bursts.metrics())
        drain_errors()
        if live and not preview_only:
            # Keep one final preview for opening the completed session offline.
            try:
                preview_file = Path(monitor["live_preview_directory"])/"latest.jpg"
                if preview_file.exists():
                    import shutil
                    shutil.copyfile(preview_file, session/"monitor/latest.jpg")
            except OSError as error:
                status.error(f"final preview publication failed: {error}")
        if fatal_errors:
            failure = RuntimeError(fatal_errors[0])
        # A failed writer may leave acquired frames unfinalized. Report all of them.
        if failure:
            status.error(failure)
            with lock:
                metrics["frames_dropped"] = max(0, metrics.get("frames_selected", metrics["frames_acquired"]) - metrics["frames_finalized"])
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
