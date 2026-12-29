"""Gracefully stop this checkout's acquisition launchers and leftover children."""
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import signal
import sys
import time

REPO = Path(__file__).resolve().parent.parent


@dataclass
class Process:
    pid: int
    parent: int
    started: str
    args: tuple[str, ...]
    cwd: Path


def read_process(pid):
    path=Path("/proc")/str(pid)
    try:
        if path.stat().st_uid != os.geteuid():
            return None
        fields=(path/"stat").read_text().rsplit(")",1)[1].split()
        args=tuple(arg.decode(errors="replace") for arg in (path/"cmdline").read_bytes().split(b"\0") if arg)
        if not args:
            return None
        return Process(pid,int(fields[1]),fields[19],args,(path/"cwd").resolve(strict=True))
    except (OSError,ValueError,IndexError):
        return None


def role(process, repo, launcher_pids=()):
    args=process.args
    module=args[args.index("-m")+1] if "-m" in args and args.index("-m")+1 < len(args) else None
    if process.cwd == repo:
        if module in ("station.session","station.benchmark"):
            return "launcher"
        if module in ("station.camera", "station.keyboard"):
            return "collector"
    executable=Path(args[0])
    if not executable.is_absolute():
        executable=process.cwd/executable
    if executable.resolve() == repo/"target/release/png-encode":
        return "encoder"
    if executable.resolve() in (repo/"target/release/audio-capture",repo/"target/release/gpio-capture"):
        return "collector"
    if module == "station.monitor" and process.cwd == repo and "--session" in args:
        return "monitor"
    if module == "http.server" and "--directory" in args:
        if process.parent in launcher_pids:
            return "monitor"
        try:
            directory=Path(args[args.index("--directory")+1]).resolve()
            metadata=json.loads((directory.parent/"session.json").read_text())
            if directory.name == "monitor" and metadata.get("software",{}).get("repository") == str(repo):
                return "monitor"
        except (OSError,ValueError,IndexError):
            pass
    return None


def processes(repo):
    entries=[p for path in Path("/proc").iterdir() if path.name.isdigit()
             if (p:=read_process(int(path.name))) is not None]
    launchers={p.pid for p in entries if role(p,repo)=="launcher"}
    return [(p,kind) for p in entries if (kind:=role(p,repo,launchers)) is not None]


def terminate(process):
    # Recheck identity and use a pidfd when available to avoid signaling a reused PID.
    descriptor=None
    try:
        if hasattr(os,"pidfd_open") and hasattr(signal,"pidfd_send_signal"):
            descriptor=os.pidfd_open(process.pid)
        current=read_process(process.pid)
        if current is None or current.started != process.started:
            return False
        if descriptor is not None:
            signal.pidfd_send_signal(descriptor,signal.SIGTERM)
        else:
            os.kill(process.pid,signal.SIGTERM)
        return True
    except ProcessLookupError:
        return False
    finally:
        if descriptor is not None:
            os.close(descriptor)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout",type=float,default=30,help="seconds to wait for queued writes to drain (default 30)")
    args=parser.parse_args()
    if sys.platform != "linux":
        parser.error("run this command on the Linux acquisition station")
    if not 0 < args.timeout <= 3600:
        parser.error("timeout must be between 0 and 3600 seconds")
    deadline=time.monotonic()+args.timeout
    sent=set()
    found=False
    next_update=0
    while True:
        active=processes(REPO)
        if not active:
            print("Archive station stopped." if found else "No archive station processes are running.")
            return
        found=True
        owned_parents={p.pid for p,_ in active}
        for process,kind in active:
            identity=(process.pid,process.started)
            if identity in sent or (kind!="launcher" and process.parent in owned_parents):
                continue
            if terminate(process):
                print(f"Stopping {kind} PID {process.pid}",flush=True)
            sent.add(identity)
        if time.monotonic() >= deadline:
            print("Still finalizing: "+", ".join(str(p.pid) for p,_ in active)+". Run again with a longer --timeout.",file=sys.stderr)
            raise SystemExit(1)
        if time.monotonic() >= next_update:
            print("Waiting for collectors to finalize queued writes...",flush=True)
            next_update=time.monotonic()+5
        time.sleep(.2)


if __name__ == "__main__":
    main()
