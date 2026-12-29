from __future__ import annotations

import ctypes
import datetime as dt
import json
import os
import shutil
from pathlib import Path
import sys
import time
import uuid


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sync_dir(path: Path, durable: bool):
    if durable and os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def publish_new(temp: Path, dest: Path, durable=False):
    if durable:
        with temp.open("rb") as f:
            os.fsync(f.fileno())
    if sys.platform == "linux":
        libc = ctypes.CDLL(None, use_errno=True)
        # RENAME_NOREPLACE: existing evidence must never be replaced.
        if libc.renameat2(-100, os.fsencode(temp), -100, os.fsencode(dest), 1):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(dest))
    else:
        os.link(temp, dest)
        temp.unlink()
    sync_dir(dest.parent, durable)


def temporary(dest: Path):
    return dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.part")


def write_json(dest: Path, value, durable=False, immutable=False):
    temp = temporary(dest)
    with temp.open("x", encoding="utf-8") as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.write("\n")
        f.flush()
        if durable:
            os.fsync(f.fileno())
    if immutable:
        publish_new(temp, dest, durable)
    else:
        os.replace(temp, dest)
        sync_dir(dest.parent, durable)


def latest(monitor: Path, filename: str, durable=False, mode="symlink"):
    temp = monitor / f".latest.{uuid.uuid4().hex}.part"
    if mode == "symlink":
        temp.symlink_to(f"../images/{filename}")
    elif mode == "copy":
        with (monitor.parent/"images"/filename).open("rb") as source, temp.open("xb") as output:
            shutil.copyfileobj(source, output)
            output.flush()
            if durable:
                os.fsync(output.fileno())
    else:
        raise ValueError("preview mode must be symlink or copy")
    os.replace(temp, monitor / "latest.jpg")
    sync_dir(monitor, durable)


def jpeg_preview(monitor: Path, image, durable=False, max_width=1280, quality=85, resample="bilinear"):
    """Publish a viewing derivative without modifying the archival pixels."""
    from PIL import Image
    preview = image.copy()
    try:
        filters={"bilinear":Image.Resampling.BILINEAR,"box":Image.Resampling.BOX,"lanczos":Image.Resampling.LANCZOS}
        preview.thumbnail((max_width, max_width), filters[resample])
        temp = monitor/f".preview.{uuid.uuid4().hex}.part"
        with temp.open("xb") as output:
            preview.save(output, format="JPEG", quality=quality)
            output.flush()
            if durable:
                os.fsync(output.fileno())
        os.replace(temp, monitor/"latest.jpg")
        sync_dir(monitor, durable)
    finally:
        preview.close()


class Status:
    def __init__(self, session: Path, collector: str, config):
        meta = json.loads((session / "session.json").read_text())
        self.path = session / "monitor" / "status" / f"{collector}.json"
        self.durable = config["durable"]
        self.interval = config["status_interval_ms"] / 1000
        self.last = 0
        self.data = dict(schema_version=1, collector=collector, session_id=meta["session_id"],
                         state="starting", started_at=now(), updated_at=now(), bytes_finalized=0,
                         error_count=0, last_error=None)
        self.publish()

    def publish(self):
        self.data["updated_at"] = now()
        write_json(self.path, self.data, self.durable)
        self.last = time.monotonic()

    def tick(self):
        if time.monotonic() - self.last >= self.interval:
            self.publish()

    def error(self, message):
        self.data["error_count"] += 1
        self.data["last_error"] = dict(timestamp=now(), message=str(message))
        print(f"{now()} {message}", file=sys.stderr, flush=True)
