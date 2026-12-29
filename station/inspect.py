"""Read-only evidence validation; never repairs or deletes acquisition files."""
import argparse
import datetime as dt
import json
from pathlib import Path
import wave


def inspect(session: Path):
    from PIL import Image
    problems = []
    counts = {}
    camera_times = []
    sizes = 0
    formats = {}
    for stream, extensions in (("audio", (".wav",)), ("images", (".jpg", ".jpeg", ".png"))):
        count = 0
        binaries = sorted(p for ext in extensions for p in (session/stream).glob(f"*{ext}"))
        for binary in binaries:
            side = binary.with_suffix(".json")
            if not side.exists():
                problems.append(f"orphan binary: {stream}/{binary.name}")
                continue
            try:
                meta = json.loads(side.read_text())
                if meta["filename"] != binary.name or int(binary.stem) != meta["sequence"]:
                    raise ValueError("sidecar identity mismatch")
                if stream == "audio":
                    with wave.open(str(binary)) as wav:
                        if (wav.getnframes(), wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (meta["sample_count"], meta["sample_rate_hz"], meta["channels"], meta["bits_per_sample"] // 8):
                            raise ValueError("WAV header mismatch")
                        if abs(wav.getnframes()/wav.getframerate()-meta["duration_seconds"]) > 1e-9:
                            raise ValueError("duration mismatch")
                        if len(wav.readframes(wav.getnframes())) != wav.getnframes()*wav.getnchannels()*wav.getsampwidth():
                            raise ValueError("truncated WAV data")
                else:
                    with Image.open(binary) as image:
                        expected_format = "PNG" if binary.suffix.lower() == ".png" else "JPEG"
                        if image.format != expected_format or meta.get("format", image.format) != image.format:
                            raise ValueError("image format mismatch")
                        if image.size != (meta["width"], meta["height"]):
                            raise ValueError("image dimensions mismatch")
                        image.load()
                        formats[image.format] = formats.get(image.format, 0) + 1
                    camera_times.append(dt.datetime.fromisoformat(meta["timestamp"].replace("Z", "+00:00")))
                    sizes += binary.stat().st_size
                count += 1
            except Exception as exc:
                problems.append(f"{stream}/{binary.name}: {exc}")
        for side in (session / stream).glob("*.json"):
            if not any(side.with_suffix(extension).exists() for extension in extensions):
                problems.append(f"sidecar missing binary: {stream}/{side.name}")
        counts[stream] = count
    for part in session.rglob("*.part"):
        problems.append(f"preserved incomplete temporary: {part.relative_to(session)}")
    events = session / "gpio/events.jsonl"
    counts["gpio_events"] = 0
    previous = 0
    if events.exists():
        lines = events.read_bytes().splitlines(keepends=True)
        for i, line in enumerate(lines):
            try:
                if not line.endswith(b"\n"):
                    raise ValueError("incomplete trailing event (ignored)")
                event = json.loads(line)
                if event["sequence"] != previous + 1 or event["button"] not in (1,2,3,4) or event["event"] not in ("pressed", "released"):
                    raise ValueError("invalid event identity or sequence")
                previous = event["sequence"]
                counts["gpio_events"] += 1
            except Exception as exc:
                problems.append(f"gpio/events.jsonl line {i+1}: {exc}")
    elapsed = (max(camera_times) - min(camera_times)).total_seconds() if len(camera_times) > 1 else 0
    camera_status_path = session / "monitor/status/camera.json"
    camera_status = json.loads(camera_status_path.read_text()) if camera_status_path.exists() else {}
    return dict(session_id=session.name, counts=counts, finalized_image_span_seconds=elapsed,
                finalized_image_interval_fps=(len(camera_times)-1)/elapsed if elapsed else None,
                frames_acquired=camera_status.get("frames_acquired"),
                observed_acquisition_fps=camera_status.get("observed_fps"),
                collector_elapsed_seconds=camera_status.get("elapsed_seconds"),
                image_bytes=sizes, image_formats=formats,
                average_image_bytes=sizes/len(camera_times) if camera_times else None,
                average_jpeg_bytes=sizes/len(camera_times) if camera_times and set(formats) == {"JPEG"} else None,
                frames_dropped=camera_status.get("frames_dropped"), cadence_missed=camera_status.get("cadence_missed"),
                problems=problems)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("session", type=Path)
    args = parser.parse_args()
    report = inspect(args.session)
    print(json.dumps(report, indent=2))
    raise SystemExit(bool(report["problems"]))
