"""Bind selected local originals to losslessly recompressed Box upload copies."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
from pathlib import Path

from hackmas.batch import save, digest


def bind(session, manifest_path, provenance_path, output):
    manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
    provenance = json.loads(Path(provenance_path).read_text(encoding='utf-8'))
    spec = importlib.util.spec_from_file_location('prepare_capture', Path(__file__).resolve().parents[1] / 'scripts/prepare-capture.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def verify(asset):
        record = provenance['files'][manifest['session'] + '/' + asset['path']]
        if record['source_sha256'] != asset['sha256'] or record['source_bytes'] != asset['bytes']:
            raise ValueError('Provenance does not match selected original')
        asset['box_sha256'] = record['upload_sha256']
        asset['box_bytes'] = record['upload_bytes']
        if asset['kind'] == 'image':
            _, raw = module.png_parts((Path(session) / asset['path']).read_bytes())
            decoded = hashlib.sha256(raw).hexdigest()
            if decoded != record['decoded_idat_sha256']:
                raise ValueError('Provenance decompressed content differs from local original')
            asset['decoded_idat_sha256'] = decoded
            asset['upload_transformation'] = record['verification']
    assets = [a for p in manifest['pages'] for a in p['assets']]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(verify, assets))
    manifest['import_provenance_sha256'] = digest(provenance_path)
    save(output, manifest)
    print(json.dumps({'verified_assets': len(assets), 'recompressed_images': sum(a['sha256'] != a['box_sha256'] for a in assets)}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session')
    parser.add_argument('manifest')
    parser.add_argument('provenance')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    bind(args.session, args.manifest, args.provenance, args.output)
