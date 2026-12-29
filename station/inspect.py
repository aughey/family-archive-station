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
    pages = sorted(session.glob('documents/document-*/pages/page-*'))
    locations = dict(audio=[session/'audio', session/'unassigned/audio']+[p/'audio' for p in pages],
                     images=[session/'images']+[p/'images' for p in pages])
    for stream, extensions in (("audio", (".wav",)), ("images", (".jpg", ".jpeg", ".png"))):
        count = 0
        binaries = sorted(p for directory in locations[stream] for ext in extensions for p in directory.glob(f"*{ext}"))
        for binary in binaries:
            side = binary.with_suffix(".json")
            if not side.exists():
                problems.append(f"orphan binary: {binary.relative_to(session)}")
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
                problems.append(f"{binary.relative_to(session)}: {exc}")
        for side in (p for directory in locations[stream] for p in directory.glob("*.json")):
            if not any(side.with_suffix(extension).exists() for extension in extensions):
                problems.append(f"sidecar missing binary: {side.relative_to(session)}")
        counts[stream] = count
    for part in session.rglob("*.part"):
        problems.append(f"preserved incomplete temporary: {part.relative_to(session)}")
    config_path = session/"config.json"
    config = json.loads(config_path.read_text()) if config_path.exists() else {}
    from .keyboard import DEFAULT_CODES
    for stream in ("gpio", "keyboard"):
        button_count = len(config.get("keyboard", {}).get("key_codes", DEFAULT_CODES)) if stream == "keyboard" else 4
        events = session / stream / "events.jsonl"
        counts[f"{stream}_events"] = 0
        previous = 0
        if events.exists():
            lines = events.read_bytes().splitlines(keepends=True)
            for i, line in enumerate(lines):
                try:
                    if not line.endswith(b"\n"):
                        raise ValueError("incomplete trailing event (ignored)")
                    event = json.loads(line)
                    if event["sequence"] != previous + 1 or event["button"] not in range(1, button_count+1) or event["event"] not in ("pressed", "released"):
                        raise ValueError("invalid event identity or sequence")
                    previous = event["sequence"]
                    counts[f"{stream}_events"] += 1
                except Exception as exc:
                    problems.append(f"{stream}/events.jsonl line {i+1}: {exc}")
    counts.update(captures=0, captures_complete=0, captures_incomplete=0)
    triggers = session/'captures/triggers.jsonl'
    requests = {}
    if triggers.exists():
        for number, line in enumerate(triggers.read_bytes().splitlines(keepends=True), 1):
            try:
                if not line.endswith(b'\n'):
                    raise ValueError('incomplete trailing trigger')
                request = json.loads(line)
                if request['sequence'] != number:
                    raise ValueError('trigger sequence mismatch')
                requests[number] = request
            except Exception as exc:
                problems.append(f'captures/triggers.jsonl line {number}: {exc}')
    for path in sorted((session/'captures').glob('*.json')):
        try:
            capture = json.loads(path.read_text())
            identity = capture['sequence']
            if path.stem != f'{identity:06}' or identity not in requests:
                raise ValueError('capture identity or trigger journal mismatch')
            request = requests.pop(identity)
            for key in ('trigger_event', 'window_start_ns', 'window_end_ns', 'clock_id'):
                if capture[key] != request[key]:
                    raise ValueError('capture window differs from its trigger request')
            if capture.get('target') != request.get('target'):
                raise ValueError('capture target differs from its trigger request')
            limit = capture.get('max_frames_per_side')
            if limit is not None:
                if type(limit) is not int or not 1 <= limit <= 5 or len(capture['frames']) > 2*limit:
                    raise ValueError('capture exceeds its ten-image/side limit')
                pivot = capture['trigger_event'].get('clock_ns')
                if pivot is not None and (sum(f['clock_ns'] < pivot for f in capture['frames']) > limit or
                                          sum(f['clock_ns'] >= pivot for f in capture['frames']) > limit):
                    raise ValueError('capture exceeds its per-side image limit')
            counts['captures'] += 1
            counts['captures_complete' if capture['complete'] else 'captures_incomplete'] += 1
            if not capture['complete']:
                problems.append(f'{path.name}: incomplete capture: '+ '; '.join(capture['reasons']))
            previous = -1
            for frame in capture['frames']:
                if not capture['window_start_ns'] <= frame['clock_ns'] <= capture['window_end_ns'] or frame['clock_ns'] <= previous:
                    raise ValueError('frame outside requested window or out of timestamp order')
                previous = frame['clock_ns']
                filename = frame['filename']
                if frame['state'] != 'saved' or not filename:
                    raise ValueError('capture references a missing frame')
                if Path(filename).name not in (f'{frame["sequence"]:06}.png', f'{frame["sequence"]:06}.jpg'):
                    raise ValueError('invalid capture frame filename')
                original = session/filename if '/' in filename else session/'images'/filename
                if not original.resolve().is_relative_to(session.resolve()):
                    raise ValueError('capture file escapes the session directory')
                if not original.is_file():
                    raise ValueError(f'missing capture image {filename}')
                sidecar = json.loads(original.with_suffix('.json').read_text())
                if sidecar['timestamp'] != frame['timestamp'] or sidecar['metadata'].get('capture_clock_ns') != frame['clock_ns']:
                    raise ValueError('capture manifest disagrees with image timestamp')
        except Exception as exc:
            problems.append(f'captures/{path.name}: {exc}')
    for identity in requests:
        problems.append(f'capture {identity}: trigger has no final manifest (interrupted capture)')
    counts.update(documents=len(list((session/'documents').glob('document-*'))), pages=len(pages), page_previews=0)
    for page in pages:
        try:
            meta = json.loads((page/'page.json').read_text())
            if meta['page_id'] != page.name or meta['document_id'] != page.parent.parent.name:
                raise ValueError('document/page folder identity mismatch')
            recordings = list((page/'audio').glob('*.wav'))
            if not recordings:
                raise ValueError('page has no narration WAV, including an empty boundary file')
            originals = sorted((page/'images').glob('*.png'))
            if meta.get('state') == 'capture_requested' and not (page/'capture.json').exists():
                raise ValueError('page capture was requested but has no final manifest')
            if len(originals) > 10:
                raise ValueError('page exceeds ten full-resolution images')
            for original in originals:
                image_meta = json.loads(original.with_suffix('.json').read_text())
                if image_meta['document_id'] != meta['document_id'] or image_meta['page_id'] != meta['page_id']:
                    raise ValueError('image belongs to a different document/page')
                expected = (image_meta['source_height'], image_meta['source_width']) if image_meta['rotation_degrees'] in (90, 270) else (image_meta['source_width'], image_meta['source_height'])
                if (image_meta['width'], image_meta['height']) != expected:
                    raise ValueError('image dimensions do not match orientation rotation')
                preview = session/image_meta['preview_file']
                if not preview.resolve().is_relative_to(page.resolve()):
                    raise ValueError('preview escapes its page directory')
                preview_meta = json.loads(preview.with_suffix('.json').read_text())
                if preview_meta['source'] != original.relative_to(session).as_posix():
                    raise ValueError('JPEG preview points to a different original')
                with Image.open(preview) as image:
                    if image.format != 'JPEG' or image.size != (preview_meta['width'], preview_meta['height']):
                        raise ValueError('JPEG preview header/metadata mismatch')
                    image.load()
                counts['page_previews'] += 1
            if originals:
                capture = json.loads((page/'capture.json').read_text())
                if capture['target']['directory'] != page.relative_to(session).as_posix():
                    raise ValueError('page capture target mismatch')
            for recording in recordings:
                audio_meta = json.loads(recording.with_suffix('.json').read_text())
                if audio_meta['document_id'] != meta['document_id'] or audio_meta['page_id'] != meta['page_id']:
                    raise ValueError('narration belongs to a different document/page')
        except Exception as exc:
            problems.append(f'{page.relative_to(session)}: {exc}')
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
