"""Bounded sequential filesystem test using an automatically removed scratch file."""
import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile
import time


def run(root, mib=256, reserve_mib=1024):
    root=Path(root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("benchmark root must be an existing directory")
    size=mib*1024*1024
    if mib <= 0 or reserve_mib < 0:
        raise ValueError("benchmark size must be positive and reserve nonnegative")
    if shutil.disk_usage(root).free < size+reserve_mib*1024*1024:
        raise ValueError("insufficient free space for scratch data and reserve")
    data=os.urandom(min(size,8*1024*1024))
    with tempfile.TemporaryFile(prefix=".archive-disk-benchmark-",dir=root) as file:
        remaining=size
        start=time.perf_counter()
        while remaining:
            piece=data[:min(remaining,len(data))]
            file.write(piece)
            remaining-=len(piece)
        file.flush()
        os.fsync(file.fileno())
        write_seconds=time.perf_counter()-start
        evicted=False
        if hasattr(os,"posix_fadvise"):
            try:
                os.posix_fadvise(file.fileno(),0,0,os.POSIX_FADV_DONTNEED)
                evicted=True
            except OSError:
                pass
        file.seek(0)
        read=0
        start=time.perf_counter()
        while block:=file.read(8*1024*1024):
            read+=len(block)
        read_seconds=time.perf_counter()-start
        if read != size:
            raise IOError("scratch read size differs from bytes written")
    return dict(test_bytes=size,write_seconds_including_fsync=write_seconds,
                write_MB_per_second=size/write_seconds/1e6,read_seconds=read_seconds,
                read_MB_per_second=size/read_seconds/1e6,file_cache_eviction_requested=evicted)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--mib",type=int,default=256)
    parser.add_argument("--reserve-mib",type=int,default=1024)
    args=parser.parse_args()
    try:
        print(json.dumps(run(args.root,args.mib,args.reserve_mib),indent=2))
    except (OSError,ValueError) as error:
        parser.exit(1,f"disk benchmark failed: {error}\n")


if __name__ == "__main__":
    main()
