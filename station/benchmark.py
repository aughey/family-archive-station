"""Bounded camera-only benchmark with private captures and a text-only report."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from .common import now, write_json
from .inspect import inspect
from .session import REPO, create_session


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--config", type=Path, default=REPO/"config.example.json")
    p.add_argument("--fps", type=float, default=2)
    p.add_argument("--frames", type=int, default=100)
    p.add_argument("--simulate", action="store_true")
    args = p.parse_args()
    if args.frames < 2:
        p.error("at least two frames required")
    c = json.loads(args.config.read_text())
    c["integrated_audio"] = False
    c.setdefault("documents", {})["enabled"] = False
    c["camera"].update(fps=args.fps, capture_mode="continuous", preview_only=False)
    c.setdefault("keyboard", {})["enabled"] = False
    c.setdefault("gpio", {})["enabled"] = False
    c.setdefault("monitor", {})["live_preview"] = False
    c["simulation"] = dict(audio=None, camera=args.simulate, gpio=None, keyboard=None)
    session, metadata = create_session(args.root, "CAMERA-BENCH", c, "Camera-only benchmark; no audio or GPIO acquisition")
    print(f"SESSION={session}", flush=True)
    command = [sys.executable, "-m", "station.camera", "--session", str(session), "--max-frames", str(args.frames)]
    if args.simulate:
        command.append("--simulate")
    with (session/"logs/camera.log").open("wb") as log:
        result = subprocess.run(command, cwd=REPO, stdout=log, stderr=log)
    report = inspect(session)
    camera_status=json.loads((session/"monitor/status/camera.json").read_text())
    for name in ("writer_workers","png_encoder","png_preset","png_strategy","peak_rss_bytes","peak_encoder_rss_bytes","startup_seconds","preview_errors","preview_skipped",
                 "image_write_seconds_total","preview_seconds_total"):
        report[name]=camera_status.get(name)
    elapsed=camera_status.get("elapsed_seconds",0)
    report["finalized_wall_fps"]=report["counts"]["images"]/elapsed if elapsed else None
    degraded = bool(report["frames_dropped"] or report["cadence_missed"])
    outcome = "error" if result.returncode or report["problems"] else "complete_with_errors" if degraded else "complete"
    metadata.update(ended_at=now(), outcome=outcome)
    write_json(session/"session.json", metadata, c["durable"])
    write_json(session/"benchmark.json", report)
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if outcome == "complete" else 1)


if __name__ == "__main__":
    main()
