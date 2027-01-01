"""Build verified lossless upload copies using only the Python standard library."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import time
import zlib

SIGNATURE = b'\x89PNG\r\n\x1a\n'
PROVENANCE = '_import-provenance.json'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def png_parts(data):
    if not data.startswith(SIGNATURE):
        raise ValueError('Invalid PNG signature')
    chunks, compressed = [], []
    offset = 8
    seen_idat = False
    ended_idat = False
    while offset < len(data):
        if offset + 12 > len(data):
            raise ValueError('Truncated PNG chunk')
        size = struct.unpack_from('>I', data, offset)[0]
        end = offset + size + 12
        if end > len(data):
            raise ValueError('Truncated PNG data')
        kind = data[offset + 4:offset + 8]
        payload = data[offset + 8:end - 4]
        crc = struct.unpack_from('>I', data, end - 4)[0]
        if zlib.crc32(kind + payload) & 0xffffffff != crc:
            raise ValueError('PNG CRC mismatch')
        if kind == b'IDAT':
            if ended_idat:
                raise ValueError('Noncontiguous IDAT chunks')
            if not seen_idat:
                chunks.append(None)
            seen_idat = True
            compressed.append(payload)
        else:
            if seen_idat:
                ended_idat = True
            chunks.append(data[offset:end])
        offset = end
        if kind == b'IEND':
            break
    if not chunks or chunks[0][4:8] != b'IHDR' or not seen_idat or kind != b'IEND' or offset != len(data):
        raise ValueError('Incomplete or unsupported PNG layout')
    decoder = zlib.decompressobj()
    raw = decoder.decompress(b''.join(compressed)) + decoder.flush()
    if not decoder.eof or decoder.unused_data:
        raise ValueError('Invalid PNG compressed stream')
    return chunks, raw


def atomic_bytes(path, data):
    temporary = path.with_name(path.name + '.import-part')
    with temporary.open('wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def save_json(path, value):
    atomic_bytes(path, (json.dumps(value, indent=2, sort_keys=True) + '\n').encode())


def inventory(root):
    files, directories = [], []
    for path in sorted(root.rglob('*')):
        if path.is_symlink() or path.is_junction():
            raise ValueError(f'Links are not supported: {path}')
        (directories if path.is_dir() else files).append(path.relative_to(root).as_posix())
    return sorted(files), sorted(directories)


def verify_source(source, manifest):
    files, directories = inventory(source)
    if files != sorted(manifest['files']) or directories != manifest['directories']:
        raise ValueError('Source inventory changed')
    for name, record in manifest['files'].items():
        if digest((source / name).read_bytes()) != record['source_sha256']:
            raise ValueError(f'Source bytes changed: {name}')
    print(f'Originals verified unchanged: {len(files)} files.', flush=True)


def verify_stage(stage, manifest):
    files, directories = inventory(stage)
    expected = sorted([*manifest['files'], PROVENANCE])
    if files != expected or directories != manifest['directories']:
        raise ValueError('Upload-copy inventory changed')
    for name, record in manifest['files'].items():
        if digest((stage / name).read_bytes()) != record['upload_sha256']:
            raise ValueError(f'Upload-copy bytes changed: {name}')
    print(f'Upload copies verified against provenance: {len(manifest["files"])} files.', flush=True)


def prepare_one(source, stage, name, previous, level):
    original = (source / name).read_bytes()
    source_hash = digest(original)
    target = stage / name
    if previous and previous['source_sha256'] != source_hash:
        raise ValueError(f'Source changed since previous preparation: {name}')
    if previous and target.is_file() and digest(target.read_bytes()) == previous['upload_sha256']:
        return name, previous
    result = original
    record = {'source_sha256': source_hash, 'source_bytes': len(original)}
    if name.lower().endswith('.png'):
        chunks, raw = png_parts(original)
        compressed = zlib.compress(raw, level)
        kind = b'IDAT'
        idat = struct.pack('>I', len(compressed)) + kind + compressed + struct.pack('>I', zlib.crc32(kind + compressed) & 0xffffffff)
        candidate = SIGNATURE + b''.join(idat if chunk is None else chunk for chunk in chunks)
        candidate_chunks, candidate_raw = png_parts(candidate)
        if candidate_chunks != chunks or candidate_raw != raw:
            raise ValueError(f'Lossless verification failed: {name}')
        if len(candidate) < len(original):
            result = candidate
        record['decoded_idat_sha256'] = digest(raw)
        record['verification'] = 'Identical decompressed IDAT bytes and identical non-IDAT chunks'
    record.update(upload_sha256=digest(result), upload_bytes=len(result))
    atomic_bytes(target, result)
    shutil.copystat(source / name, target)
    if digest(target.read_bytes()) != record['upload_sha256']:
        raise ValueError(f'Staged file verification failed: {name}')
    return name, record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--workers', type=int, default=min(8, max(1, (os.cpu_count() or 2) // 2)))
    parser.add_argument('--level', type=int, choices=range(1, 10), default=6)
    parser.add_argument('--verify-source', action='store_true')
    args = parser.parse_args()
    source, stage = args.source.resolve(), args.stage.resolve()
    if source == stage or source in stage.parents or stage in source.parents:
        raise ValueError('Source and staging directories must be separate trees')
    if args.workers < 1:
        raise ValueError('Workers must be positive')
    if args.verify_source:
        manifest = json.loads((stage / PROVENANCE).read_text())
        verify_source(source, manifest)
        verify_stage(stage, manifest)
        return
    files, directories = inventory(source)
    if PROVENANCE in files:
        raise ValueError(f'Source already contains reserved name {PROVENANCE}')
    if not files:
        raise ValueError('Empty source')
    # Store restart state outside the upload tree; only the final provenance is uploaded.
    stage.parent.mkdir(parents=True, exist_ok=True)
    state_path = stage.parent / (stage.name + '.state.json')
    state = json.loads(state_path.read_text()) if state_path.exists() else {
        'source_root': str(source), 'files': {}, 'directories': directories,
        'source_folder': source.name, 'compression': {'algorithm': 'zlib', 'level': args.level, 'version': zlib.ZLIB_VERSION},
    }
    if state['source_root'] != str(source) or state['directories'] != directories or not set(state['files']).issubset(files):
        raise ValueError('Staging state belongs to a different or changed source; select a fresh stage directory')
    if state['compression']['level'] != args.level:
        raise ValueError('Compression level changed; select a fresh staging directory')
    # Refuse unexpected stage files, including leftovers from unrelated captures.
    if stage.exists():
        for existing in stage.rglob('*'):
            if existing.is_symlink() or existing.is_junction():
                raise ValueError(f'Link in staging directory: {existing}')
            relative = existing.relative_to(stage).as_posix()
            if existing.is_file() and relative not in files and relative != PROVENANCE and not relative.endswith('.import-part'):
                raise ValueError(f'Unexpected staging file: {relative}')
    stage.mkdir(exist_ok=True)
    for directory in directories:
        (stage / directory).mkdir(parents=True, exist_ok=True)
    save_json(state_path, state)
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(prepare_one, source, stage, name, state['files'].get(name), args.level) for name in files]
        for count, future in enumerate(as_completed(futures), 1):
            name, record = future.result()
            state['files'][name] = record
            if count % 25 == 0 or count == len(files):
                save_json(state_path, state)
                print(f'Prepared/verified {count}/{len(files)} files ({time.monotonic()-started:.0f}s).', flush=True)
    verify_source(source, state)
    # Remove only our interrupted temporary writes after every source file is ready.
    for temporary in stage.rglob('*.import-part'):
        if temporary.relative_to(stage).as_posix() not in files:
            temporary.unlink()
    provenance = {key: value for key, value in state.items() if key != 'source_root'}
    save_json(stage / PROVENANCE, provenance)
    before = sum(record['source_bytes'] for record in state['files'].values())
    after = sum(record['upload_bytes'] for record in state['files'].values())
    print(f'Lossless copies ready: {before:,} -> {after:,} bytes; saved {before-after:,} bytes. Stage: {stage}', flush=True)


if __name__ == '__main__':
    main()
