"""Repair one failed, inactive document without repeating completed transcription."""
import argparse
import json
from pathlib import Path
import re
import shutil

try:
    from .batch import work, save
except ImportError:
    from batch import work, save


def repair(document, main, output, manifest_path, state):
    if not re.fullmatch(r'document-[0-9]{6}', document):
        raise ValueError('Invalid document ID')
    main, output = Path(main), Path(output)
    destination = main / 'documents' / (document + '.json')
    if destination.exists():
        return
    manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
    manifest['pages'] = [p for p in manifest['pages'] if p['page'].startswith('documents/' + document + '/')]
    if not manifest['pages']:
        raise ValueError('Document missing from manifest')
    output.mkdir(parents=True, exist_ok=True)
    (output / 'transcripts').mkdir(exist_ok=True)
    for page in manifest['pages']:
        for asset in page['assets']:
            if asset['kind'] == 'audio':
                source = main / 'transcripts' / (asset['sha256'] + '.json')
                if not source.exists():
                    raise ValueError('Repair requires every narration transcript to be cached')
                shutil.copyfile(source, output / 'transcripts' / source.name)
    plan = output / 'repair-input.json'
    save(plan, manifest)
    work(plan, state, output)
    status = json.loads((output / 'status.json').read_text(encoding='utf-8'))
    if status['errors']:
        raise ValueError('Document repair incomplete')
    result = json.loads((output / 'documents' / (document + '.json')).read_text(encoding='utf-8'))
    save(destination, result)
    shutil.copyfile(output / 'source-manifest.json', main / (document + '-repair-source-manifest.json'))
    save(main / (document + '-repair-status.json'), {'document': document, 'status': 'recovered',
         'narration_reused': len([a for p in manifest['pages'] for a in p['assets'] if a['kind'] == 'audio']),
         'source_manifest_sha256': result['source_manifest_sha256']})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('document')
    parser.add_argument('--main', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--state', required=True)
    args = parser.parse_args()
    repair(args.document, args.main, args.output, args.manifest, args.state)
