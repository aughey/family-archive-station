#!/usr/bin/env python3
"""Persist this checkout's ALSA build dependency without changing the OS."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, default=Path.home()/"archive-build-deps",
                        help="directory containing an unpacked Debian libasound2-dev package")
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("this helper is for native Linux builds")
    repo = Path(__file__).resolve().parent.parent
    prefix = args.prefix.expanduser().resolve()
    candidates = list(prefix.glob("usr/lib/*/pkgconfig/alsa.pc"))
    if len(candidates) != 1:
        parser.error("expected one usr/lib/*/pkgconfig/alsa.pc under --prefix; install libasound2-dev or unpack its Debian package first")
    source = candidates[0]
    if not (source.parent.parent/"libasound.so").is_file():
        parser.error("the unpacked libasound.so link does not resolve; install libasound2-dev or provide its matching ALSA runtime library")
    if not (prefix/"usr/include/alsa/asoundlib.h").is_file():
        parser.error("ALSA development headers are missing from the unpacked package")
    config = repo/".cargo/config.toml"
    contents = '''# Generated machine-local build configuration; do not commit.
[env]
PKG_CONFIG_PATH = { value = "local/build/pkgconfig", relative = true, force = false }
'''
    if config.exists() and config.read_text() != contents:
        parser.error(".cargo/config.toml already contains other settings; preserve it and add local/build/pkgconfig to its PKG_CONFIG_PATH instead")
    local_pc = repo/"local/build/pkgconfig/alsa.pc"
    local_pc.parent.mkdir(parents=True, exist_ok=True)
    # Relocate only ALSA's pkg-config record. A global pkg-config sysroot would
    # also redirect unrelated native dependencies, so do not set one.
    lines = source.read_text().splitlines()
    lines = [f"prefix={prefix}/usr" if line.startswith("prefix=") else
             "exec_prefix=${prefix}" if line.startswith("exec_prefix=") else line
             for line in lines]
    local_pc.write_text("\n".join(lines)+"\n")
    env = os.environ.copy()
    env.pop("PKG_CONFIG_SYSROOT_DIR", None)
    env["PKG_CONFIG_PATH"] = str(local_pc.parent)
    subprocess.run(["pkg-config", "--libs", "--cflags", "alsa"], env=env, check=True)
    config.parent.mkdir(exist_ok=True)
    if not config.exists():
        with config.open("x") as output:
            output.write(contents)
    print("Configured this checkout. Fresh shells can run: cargo build --release --locked")
    print("No system packages or shell startup files changed.")


if __name__ == "__main__":
    main()
