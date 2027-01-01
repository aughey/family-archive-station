"""Create or revoke a share on the viewer host; private state is never served."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, default=Path(os.environ.get('VIEWER_STATE', '/home/sprite/archive-viewer/private')))
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('create')
    create.add_argument('--root-id', required=True)
    create.add_argument('--title', required=True)
    create.add_argument('--base-url', required=True)
    create.add_argument('--days', type=int, default=90)
    create.add_argument('--output', required=True, type=Path)
    revoke = commands.add_parser('revoke')
    revoke.add_argument('--share-id', required=True)
    args = parser.parse_args()
    directory = args.state / 'shares'
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)
    if args.command == 'revoke':
        if len(args.share_id) != 64 or any(c not in '0123456789abcdef' for c in args.share_id):
            parser.error('Invalid share ID')
        (directory / (args.share_id + '.json')).unlink()
        print('Revoked share:', args.share_id)
        return
    if not args.root_id.isdigit() or args.days < 1 or not args.base_url.startswith('https://'):
        parser.error('A Box folder ID, HTTPS URL and positive expiry are required')
    if args.output.exists():
        parser.error('Output already exists')
    token = secrets.token_urlsafe(32)
    share_id = hashlib.sha256(token.encode()).hexdigest()
    record = {'root_id': args.root_id, 'title': args.title, 'expires_at': time.time() + args.days * 86400}
    path = directory / (share_id + '.json')
    path.write_text(json.dumps(record))
    path.chmod(0o600)
    with args.output.open('x') as output:
        json.dump({'share_id': share_id, 'url': args.base_url.rstrip('/') + '/#' + token,
                   'expires_at': record['expires_at']}, output, indent=2)
    args.output.chmod(0o600)
    print('Created share:', share_id, '(link saved privately)')


if __name__ == '__main__':
    main()
