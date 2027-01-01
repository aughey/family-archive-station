"""Catch accidental private archive publication; this supplements manual review."""
import json
from pathlib import Path
import re
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    paths = subprocess.check_output(
        ['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=root
    ).decode('utf-8').split('\0')
    errors = []
    private_parts = {'local', 'captures', 'sessions', 'transcripts'}
    media = {'.png', '.jpg', '.jpeg', '.wav', '.mp3', '.mp4', '.mov', '.zip', '.pdf'}
    approved_samples = {'000306.png', '000320.png'}
    patterns = {
        'private key': rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',
        'credential': rb'(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[A-Z0-9]{16})',
        'signed capability': rb'(?:X-Amz-Signature=|[?&](?:access_token|share_token)=)[A-Za-z0-9%_-]{16,}',
        'private Box locator': rb'https://app\.box\.com/(?:file|folder)/[0-9]+',
        'sealed private object locator': rb's3://[^\s/]+/objects/sha256/[a-f0-9]{64}',
    }
    for name in sorted(set(filter(None, paths))):
        path = Path(name)
        if private_parts.intersection(path.parts) or '.private.' in path.name:
            errors.append(f'{name}: private archive path')
        if path.suffix.lower() in media and name not in approved_samples:
            errors.append(f'{name}: media or bundle requires publication review')
        source = root / path
        if not source.is_file():
            continue
        data = source.read_bytes()
        for label, pattern in patterns.items():
            if re.search(pattern, data, re.I):
                errors.append(f'{name}: {label}')
    catalog = json.loads((root / 'docs/archive-catalog.json').read_text(encoding='utf-8'))
    public_keys = {'schema_version', 'corpus_id', 'purpose', 'private_catalog_path', 'privacy_notice'}
    if set(catalog) != public_keys or catalog.get('private_catalog_path') != 'local/private-archive/archive-catalog.json':
        errors.append('docs/archive-catalog.json: public notice must not contain private registry entries')
    if errors:
        print('\n'.join(errors), file=sys.stderr)
        return 1
    print('Public-content checks passed. Manual review is still required for family details and sample images.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
