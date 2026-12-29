"""Lightweight process coordinator. No application HTTP backend."""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import errno
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import tempfile
import uuid

from .common import Status, latest, now, publish_new, write_json

REPO = Path(__file__).resolve().parent.parent


def gpio_enabled(c):
    return c.get("gpio", {}).get("enabled", False)


def keyboard_enabled(c):
    return c.get("keyboard", {}).get("enabled", False)


def audio_environment(c, config_path, base_environment=None):
    """Prepare explicit ALSA adapter paths for the process owning microphone input."""
    env = dict(os.environ if base_environment is None else base_environment)
    for field, variable, directory in (("alsa_config_path", "ALSA_CONFIG_PATH", False),
                                       ("alsa_plugin_dir", "ALSA_PLUGIN_DIR", True)):
        selected = c["audio"].get(field)
        if selected is None:
            continue
        path = Path(selected).expanduser()
        if not path.is_absolute():
            path = config_path.resolve().parent/path
        path = path.resolve()
        if not (path.is_dir() if directory else path.is_file()):
            raise ValueError(f"audio.{field} does not point to an existing {'directory' if directory else 'file'}: {path}")
        env[variable] = str(path)
        c["audio"][field] = str(path)
    return env


def validate(c):
    if keyboard_enabled(c):
        from .keyboard import validate as validate_keyboard
        validate_keyboard(c["keyboard"])
        if gpio_enabled(c):
            raise ValueError("select keyboard or GPIO capture, not both")
    if c.get("monitor", {}).get("preview_mode", "symlink") not in ("symlink", "copy"):
        raise ValueError("monitor.preview_mode must be symlink or copy")
    if c["status_interval_ms"] < 50 or not 0 <= c["min_free_bytes"] <= c["warn_free_bytes"]:
        raise ValueError("invalid status interval or storage thresholds")
    a, cam = c["audio"], c["camera"]
    structured = c.get("documents", {}).get("enabled", False)
    cam["document_workflow"] = structured
    if structured:
        if not c.get("integrated_audio") or cam.get("capture_mode") != "triggered":
            raise ValueError("document workflow requires integrated audio and triggered capture")
        if c["documents"].get("portrait_rotation_degrees", 90) not in (90, 270):
            raise ValueError("portrait_rotation_degrees must be 90 or 270")
        if c["documents"].get("landscape_rotation_degrees", 0) not in (0, 180):
            raise ValueError("landscape_rotation_degrees must be 0 or 180")
        if cam.get("format", "png") != "png":
            raise ValueError("document originals must use lossless PNG")
    import math
    holdback = a.get("boundary_holdback_seconds", 1.0)
    if type(holdback) not in (int, float) or not math.isfinite(holdback) or not .1 <= holdback <= 5:
        raise ValueError("audio.boundary_holdback_seconds must be between 0.1 and 5")
    from .burst import validate as validate_burst
    validate_burst(cam, c.get("keyboard", {}), c.get("monitor", {}))
    monitor = c.get("monitor", {})
    if not 1 <= monitor.get("preview_fps", 8) <= 15 or not 320 <= monitor.get("preview_width", 960) <= 1280:
        raise ValueError("preview_fps must be 1-15 and preview_width 320-1280")
    if str(cam.get("format", "png")).lower() not in ("png", "jpeg"):
        raise ValueError("camera.format must be png or jpeg")
    if not isinstance(cam.get("png_compress_level", 1), int) or not 0 <= cam.get("png_compress_level", 1) <= 9:
        raise ValueError("camera.png_compress_level must be an integer from 0 to 9")
    if not isinstance(cam.get("writer_workers", 3), int) or not 1 <= cam.get("writer_workers", 3) <= 4:
        raise ValueError("camera.writer_workers must be an integer from 1 to 4")
    if cam.get("png_strategy", "rle") not in ("default", "rle", "huffman"):
        raise ValueError("camera.png_strategy must be default, rle or huffman")
    if cam.get("png_encoder", "pillow") not in ("pillow","rust") or cam.get("png_preset", "fast") not in ("fast","fastest"):
        raise ValueError("invalid PNG encoder or preset")
    monitor = c.get("monitor", {})
    if not 1 <= monitor.get("preview_jpeg_quality", 85) <= 100 or not 1 <= monitor.get("preview_max_width", 1280) <= 8192:
        raise ValueError("invalid monitor preview quality or width")
    if monitor.get("preview_resample", "bilinear") not in ("bilinear", "box", "lanczos"):
        raise ValueError("invalid monitor.preview_resample")
    if not (8000 <= a["sample_rate_hz"] <= 192000 and .001 <= a["segment_seconds"] <= 3600 and 1 <= a["queue_blocks"] <= 4096):
        raise ValueError("invalid audio configuration")
    if not (0 < cam["fps"] <= 10 and cam["width"] > 0 and cam["height"] > 0 and 1 <= cam["queue_frames"] <= 16 and 1 <= cam.get("jpeg_quality", 95) <= 100):
        raise ValueError("invalid camera configuration")
    if gpio_enabled(c):
        g = c["gpio"]
        if len(g["offsets"]) != 4 or len(set(g["offsets"])) != 4 or any(not isinstance(n, int) or n < 0 for n in g["offsets"]) or not 1 <= g["poll_ms"] <= 10 or not 0 <= g["debounce_ms"] <= 1000:
            raise ValueError("invalid GPIO mapping/debounce")
    for section in (a, cam):
        if not 0 <= section["writer_delay_ms"] <= 10000:
            raise ValueError("invalid writer delay")


def capabilities(root: Path, preview_mode="symlink"):
    if os.name != "posix":
        raise RuntimeError("session launcher requires Linux/POSIX file publication; run on the Pi")
    if preview_mode not in ("symlink", "copy"):
        raise ValueError("preview mode must be symlink or copy")
    probe = root / f".archive-probe-{uuid.uuid4().hex}"
    probe.mkdir()
    try:
        a, b = probe / "a", probe / "b"
        a.write_bytes(b"first")
        publish_new(a, b)
        a.write_bytes(b"second")
        try:
            publish_new(a, b)
        except FileExistsError:
            pass
        else:
            raise RuntimeError("filesystem permits evidence overwrite")
        link = probe / "link"
        if preview_mode == "symlink":
            try:
                link.symlink_to("b")
            except OSError as exc:
                raise RuntimeError("archive filesystem cannot create preview symlinks; use --preview-mode copy for exFAT, or choose a filesystem with symlink support; recording has not started") from exc
        else:
            shutil.copyfile(b, link)
        held = link.open("rb")
        try:
            replacement = probe / "replacement"
            if preview_mode == "symlink":
                replacement.symlink_to("a")
            else:
                shutil.copyfile(a, replacement)
            os.replace(replacement, link)
            if held.read() != b"first" or link.read_bytes() != b"second":
                raise RuntimeError("filesystem does not satisfy publication contract")
        finally:
            held.close()
    finally:
        shutil.rmtree(probe)  # only the newly created, unique probe directory


def create_session(root: Path, box: str, c, notes=""):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", box):
        raise ValueError("box ID must contain only letters, digits, underscore and hyphen")
    if not 2024 <= dt.datetime.now(dt.timezone.utc).year <= 2100:
        raise RuntimeError("system UTC clock is implausible; set it before acquisition")
    validate(c)
    if str(c["camera"].get("format", "png")).lower() == "png":
        # PNG originals always get a separately encoded regular JPEG preview.
        c.setdefault("monitor", {})["preview_mode"] = "copy"
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    capabilities(root, c.get("monitor", {}).get("preview_mode", "symlink"))
    if shutil.disk_usage(root).free <= c["min_free_bytes"]:
        raise RuntimeError("free space below critical threshold")
    boxdir = root / box
    boxdir.mkdir(exist_ok=True)
    base = dt.datetime.now(dt.timezone.utc).strftime("session-%Y%m%dT%H%M%SZ")
    for suffix in range(10000):
        session = boxdir / (base + (f"-{suffix:03}" if suffix else ""))
        try:
            session.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise RuntimeError("unable to allocate session")
    subdirs = (["documents"] if c.get("documents", {}).get("enabled", False) else ["audio", "images"]) + ["monitor/status", "logs"]
    if gpio_enabled(c):
        subdirs.append("gpio")
    if keyboard_enabled(c):
        subdirs.append("keyboard")
    for sub in subdirs:
        (session / sub).mkdir(parents=True)
    shutil.copytree(REPO / "dashboard/dist", session / "monitor", dirs_exist_ok=True)
    try:
        version = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        version = "unversioned"
    metadata = dict(schema_version=1, session_id=session.name, box_id=box, started_at=now(),
                    ended_at=None, outcome="starting", configuration=c, software=dict(version="0.1.0", commit=version, python=sys.version.split()[0], repository=str(REPO)), notes=notes)
    write_json(session / "config.json", c, c["durable"], immutable=True)
    write_json(session / "session.json", metadata, c["durable"])
    return session, metadata


def serve_smoke(session, port, host="127.0.0.1", preview_mode="symlink"):
    import urllib.request
    # Check the ordinary static server reads the selected preview publication type.
    probe = session / ".http-probe"
    probe.write_bytes(b"archive-static-symlink-ok")
    exposed = session / "monitor/.http-probe"
    if preview_mode == "symlink":
        exposed.symlink_to("../.http-probe")
    else:
        shutil.copyfile(probe, exposed)
    try:
        for _ in range(30):
            try:
                with urllib.request.urlopen(f"http://{host}:{port}/.http-probe", timeout=.3) as response:
                    if response.read() != b"archive-static-symlink-ok":
                        raise RuntimeError("static preview smoke test failed")
                return
            except OSError:
                time.sleep(.1)
        raise RuntimeError("static server did not become ready")
    finally:
        exposed.unlink(missing_ok=True)
        probe.unlink(missing_ok=True)


def check_monitor_address(host, port):
    """Match the static server's POSIX address reuse during preflight."""
    try:
        with socket.socket() as sock:
            if os.name == "posix":
                # Like http.server, allow immediate restart after HTTP clients
                # leave TIME_WAIT sockets. An active listener still conflicts.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            raise RuntimeError(
                f"monitor address {host}:{port} is already in use; "
                "if another station is running, stop it with sh stop-session.sh, "
                "or choose a different monitor port with --port 8081; recording has not started"
            ) from error
        raise RuntimeError(f"cannot bind monitor address {host}:{port}: {error}") from error


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--box", required=True)
    p.add_argument("--config", type=Path, default=REPO / "config.example.json")
    p.add_argument("--fps", type=float)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--preview-only", action="store_true", help="live camera view without archival images; audio/keypad still record")
    modes.add_argument("--triggered", action="store_true", help="keypad Enter saves pre/post-trigger frame windows")
    modes.add_argument("--continuous", action="store_true", help="save images continuously at camera.fps")
    p.add_argument("--preview-fps", type=float, help="live preview cadence (1-15)")
    p.add_argument("--simulate", action="store_true")
    p.add_argument("--simulate-audio", action="store_true")
    p.add_argument("--simulate-gpio", action="store_true")
    p.add_argument("--keyboard", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--keyboard-device", help="stable /dev/input/by-id/*-event-kbd path; enables keyboard capture")
    p.add_argument("--simulate-keyboard", action="store_true")
    p.add_argument("--gpio", action=argparse.BooleanOptionalAction, default=None,
                   help="enable/disable button recording; defaults to config gpio.enabled (false)")
    p.add_argument("--duration", type=float)
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--bind", help="monitor IPv4 bind address; 0.0.0.0 enables LAN access (overrides config monitor.bind)")
    p.add_argument("--preview-mode", choices=("symlink", "copy"), help="copy supports filesystems such as exFAT; overrides monitor.preview_mode")
    p.add_argument("--notes", default="")
    args = p.parse_args()
    c = json.loads(args.config.read_text())
    if args.triggered:
        c["camera"].update(capture_mode="triggered", preview_only=False)
        c.setdefault("monitor", {})["live_preview"] = True
    elif args.continuous:
        c["camera"].update(capture_mode="continuous", preview_only=False)
        c.setdefault("documents", {})["enabled"] = False
    if args.preview_only:
        c.setdefault("documents", {})["enabled"] = False
        c["camera"]["capture_mode"] = "continuous"
        c["camera"]["preview_only"] = True
        c.setdefault("monitor", {})["live_preview"] = True
    if args.preview_fps is not None:
        c.setdefault("monitor", {})["preview_fps"] = args.preview_fps
    if c["camera"].get("preview_only"):
        # Preview sessions can live in /tmp without an SSD or archive-sized reserve.
        c["min_free_bytes"], c["warn_free_bytes"] = 100_000_000, 500_000_000
    g = c.setdefault("gpio", {})
    g["enabled"] = args.gpio if args.gpio is not None else (args.simulate_gpio or g.get("enabled", False))
    k = c.setdefault("keyboard", {})
    k["enabled"] = args.keyboard if args.keyboard is not None else (bool(args.keyboard_device) or args.simulate_keyboard or k.get("enabled", False))
    if args.keyboard_device:
        k["device"] = args.keyboard_device
    if keyboard_enabled(c):
        g["enabled"] = False
    enabled_collectors = ["audio", "camera"] + (["gpio"] if gpio_enabled(c) else []) + (["keyboard"] if keyboard_enabled(c) else [])
    try:
        bind = str(ipaddress.IPv4Address(args.bind or c.get("monitor", {}).get("bind", "127.0.0.1")))
    except ipaddress.AddressValueError:
        p.error("monitor bind must be an IPv4 address, such as 127.0.0.1 or 0.0.0.0")
    c.setdefault("monitor", {})["bind"] = bind
    if args.preview_mode is not None:
        if args.preview_mode == "symlink" and str(c["camera"].get("format", "png")).lower() == "png":
            p.error("PNG archives use a separately generated JPEG preview; use --preview-mode copy")
        c["monitor"]["preview_mode"] = args.preview_mode
    if args.fps is not None:
        c["camera"]["fps"] = args.fps
    simulated = dict(audio=args.simulate or args.simulate_audio, camera=args.simulate, gpio=args.simulate or args.simulate_gpio, keyboard=args.simulate or args.simulate_keyboard)
    c["simulation"] = {name: simulated[name] for name in enabled_collectors}
    try:
        audio_env = None if c["simulation"]["audio"] else audio_environment(c, args.config)
    except ValueError as error:
        p.error(str(error))
    if args.duration is not None and args.duration <= 0:
        p.error("duration must be positive")
    # Validate prerequisites before allocating a session.
    if keyboard_enabled(c) and not c["simulation"]["keyboard"]:
        from .keyboard import KeyboardDevice, validate as validate_keyboard
        try:
            validate_keyboard(k)
            device = KeyboardDevice(k)
            device.close()
        except (OSError, RuntimeError, ValueError) as error:
            p.error(f"cannot capture keyboard: {error}; ensure this account has input-device permission")
    binaries = ([] if c.get("integrated_audio") else ["audio-capture"]) + (["gpio-capture"] if gpio_enabled(c) else [])
    if c.get("integrated_audio") and not c["simulation"]["audio"]:
        from .audio import library_path
        if not library_path().is_file():
            p.error("build the in-process audio library: cargo build --release --locked -p audio-capture")
    if not c["camera"].get("preview_only") and str(c["camera"].get("format","png")).lower()=="png" and c["camera"].get("png_encoder","pillow")=="rust":
        binaries.append("png-encode")
    for name in binaries:
        if not (REPO / "target/release" / name).is_file():
            p.error("build the Rust collectors first: cargo build --release --locked")
    if not (REPO / "dashboard/dist/index.html").is_file():
        p.error("build dashboard first: cd dashboard && npm ci && npm run build")
    if gpio_enabled(c) and not c["simulation"]["gpio"] and not c["gpio"].get("chip"):
        p.error("set gpio.chip after checking gpioinfo, or use --no-gpio (or --simulate-gpio for testing)")
    try:
        check_monitor_address(bind, args.port)
    except RuntimeError as error:
        p.error(str(error))
    ram_preview = None
    if c.get("monitor", {}).get("live_preview", False):
        try:
            validate(c)
            ram_preview = tempfile.TemporaryDirectory(prefix="archive-preview-", dir="/dev/shm")
            c["monitor"]["live_preview_directory"] = ram_preview.name
        except (ValueError, OSError) as error:
            p.error(f"cannot allocate live preview in RAM: {error}")
    try:
        session, meta = create_session(args.root, args.box, c, args.notes)
    except (OSError, RuntimeError, ValueError) as error:
        p.error(f"cannot start acquisition: {error}")
    status = Status(session, "session", c)
    status.data.update(box_id=args.box, session_id=session.name, started_at=meta["started_at"],
                       min_free_bytes=c["min_free_bytes"], warn_free_bytes=c["warn_free_bytes"], simulation=c["simulation"], enabled_collectors=enabled_collectors)
    stop = False
    def request_stop(*_):
        nonlocal stop
        stop = True
    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    processes = {}
    logs = []
    reported = set()
    failure = None
    start = time.monotonic()
    collector_errors = {}
    last_health_check = 0

    def check_capture_errors():
        for name in enabled_collectors:
            try:
                value = json.loads((session / f"monitor/status/{name}.json").read_text())
                count = int(value.get("error_count", 0))
                if count > collector_errors.get(name, 0):
                    detail = value.get("last_error") or {}
                    status.error(f"{name} reported {count} capture errors: {detail.get('message', 'see collector status')}")
                collector_errors[name] = count
            except (OSError, ValueError, TypeError):
                pass
        status.data["collector_error_counts"] = dict(collector_errors)
    display_host = socket.gethostname() if bind == "0.0.0.0" else bind
    print(f"SESSION={session}\nDashboard: http://{display_host}:{args.port} (bound to {bind})\nCtrl+C stops owned collectors and drains writes.", flush=True)
    try:
        commands = {"camera": [sys.executable, "-m", "station.camera"]}
        if not c.get("integrated_audio"):
            commands["audio"] = [str(REPO / "target/release/audio-capture")]
        if gpio_enabled(c):
            commands["gpio"] = [str(REPO / "target/release/gpio-capture")]
        for name, command in commands.items():
            command += ["--session", str(session)]
            if c["simulation"][name]:
                command += ["--simulate"]
            log = (session / "logs" / f"{name}.log").open("ab", buffering=0)
            logs.append(log)
            # Separate process sessions prevent terminal Ctrl+C from interrupting
            # child writers; the launcher sends one explicit graceful signal.
            processes[name] = subprocess.Popen(command, cwd=REPO, stdout=log, stderr=log,
                                               env=audio_env if name == "audio" or (name == "camera" and c.get("integrated_audio")) else None, start_new_session=True)
        log = (session / "logs/http.log").open("ab", buffering=0)
        logs.append(log)
        processes["http"] = subprocess.Popen([sys.executable, "-m", "station.monitor", "--port", str(args.port), "--bind", bind, "--session", str(session)], stdout=log, stderr=log, start_new_session=True)
        status.data["process_ids"] = {name: proc.pid for name, proc in processes.items()}
        if c.get("integrated_audio"):
            status.data["process_ids"]["audio"] = processes["camera"].pid
        if keyboard_enabled(c):
            # Logical streams share the same acquisition process.
            status.data["process_ids"]["keyboard"] = processes["camera"].pid
        serve_smoke(session, args.port, "127.0.0.1" if bind == "0.0.0.0" else bind,
                    c.get("monitor", {}).get("preview_mode", "symlink"))
        status.data["state"] = "recording"
        while not stop:
            if time.monotonic() - last_health_check >= c["status_interval_ms"] / 1000:
                check_capture_errors()
                last_health_check = time.monotonic()
            free = shutil.disk_usage(session).free
            status.data.update(free_bytes=free, low_space=free < c["warn_free_bytes"],
                               process_exits={k: v.poll() for k, v in processes.items()})
            if free < c["min_free_bytes"]:
                raise RuntimeError("critical free-space threshold reached; stopping capture")
            for name, proc in processes.items():
                if proc.poll() is not None and name not in reported:
                    reported.add(name)
                    status.error(f"{name} exited with code {proc.returncode}; other collectors continue")
                    failure = failure or RuntimeError("one or more processes exited early")
                if name != "http" and f"ready:{name}" not in reported:
                    try:
                        value = json.loads((session / f"monitor/status/{name}.json").read_text())
                        if value["state"] in ("recording", "error"):
                            print(f"{name}: {value['state']}" + (" (SIMULATED)" if c["simulation"][name] else ""), flush=True)
                            reported.add(f"ready:{name}")
                    except (OSError, ValueError):
                        pass
                    if time.monotonic() - start > 15 and f"ready:{name}" not in reported:
                        status.error(f"{name} has not reported ready after 15 seconds")
                        reported.add(f"ready:{name}")
                        failure = failure or RuntimeError("collector readiness timeout")
            status.tick()
            if args.duration and time.monotonic() - start >= args.duration:
                break
            if all(processes[n].poll() is not None for n in commands):
                break
            time.sleep(.05)
    except BaseException as exc:
        failure = exc
        status.error(exc)
    finally:
        status.data["state"] = "stopping"
        status.publish()
        for name, proc in processes.items():
            if name != "http" and proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
        # Never kill a writing worker on a fixed timeout. Keep status alive while
        # queues drain; an operator can inspect logs if a device is stuck.
        while any(proc.poll() is None for name, proc in processes.items() if name != "http"):
            status.data["free_bytes"] = shutil.disk_usage(session).free
            status.tick()
            time.sleep(.1)
        if "http" in processes and processes["http"].poll() is None:
            processes["http"].terminate()
            processes["http"].wait()
        exits = {name: proc.returncode for name, proc in processes.items()}
        if c.get("integrated_audio") and "camera" in exits:
            exits["audio"] = exits["camera"]
        if keyboard_enabled(c) and "camera" in exits:
            exits["keyboard"] = exits["camera"]
        if any(code != 0 for name, code in exits.items() if name != "http"):
            failure = failure or RuntimeError("collector failed; inspect logs and status")
        check_capture_errors()
        outcome = "error" if failure else "complete_with_errors" if any(collector_errors.values()) else "complete"
        meta.update(ended_at=now(), outcome=outcome, process_exits=exits, collector_error_counts=collector_errors)
        write_json(session / "session.json", meta, c["durable"])
        status.data.update(state="stopped" if outcome == "complete" else "error", ended_at=meta["ended_at"], process_exits=exits, outcome=meta["outcome"])
        status.publish()
        for log in logs:
            log.close()
        print(f"Stopped: {meta['outcome']} — {session}", flush=True)
    if meta["outcome"] != "complete":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
