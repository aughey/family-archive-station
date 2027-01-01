"""Publish a small review file through the Fly Box connector; no Box token required."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import urllib.request
import uuid


def call(gateway, path, body=None, content_type='application/json'):
    request = urllib.request.Request(gateway + path, data=body,
        headers={'Content-Type': content_type})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def publish(gateway, folder_id, file):
    if not gateway.startswith(('https://api.sprites.dev/v1/gateway/box/',
                               'http://sprite.internal/v1/gateway/box/')):
        raise ValueError('Expected Fly Box gateway URL')
    if not folder_id.isdigit():
        raise ValueError('Invalid Box folder ID')
    if file.stat().st_size > 49 * 1024 * 1024:
        raise ValueError('Review file exceeds the connector upload budget')
    content = file.read_bytes()
    boundary = 'archive-' + uuid.uuid4().hex
    # Box requires attributes before the file part. Unique names avoid replacing reviews.
    name = uuid.uuid4().hex[:12] + '-' + file.name
    attributes = json.dumps({'name': name, 'parent': {'id': folder_id}}).encode()
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="attributes"\r\n\r\n'.encode()
        + attributes + f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="review"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
        + content + f'\r\n--{boundary}--\r\n'.encode())
    result = json.loads(call(gateway, '/upload/files/content', body,
                            'multipart/form-data; boundary=' + boundary))
    uploaded = result['entries'][0]
    downloaded = call(gateway, '/2.0/files/' + uploaded['id'] + '/content')
    if hashlib.sha256(content).digest() != hashlib.sha256(downloaded).digest():
        raise ValueError('Box read-back checksum mismatch')
    return {'file_id': uploaded['id'], 'name': uploaded['name'], 'folder_id': folder_id,
            'sha256': hashlib.sha256(content).hexdigest(), 'verified': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    parser.add_argument('--folder-id', required=True)
    args = parser.parse_args()
    print(json.dumps(publish(os.environ['BOX_GATEWAY_URL'], args.folder_id, args.file), indent=2))
