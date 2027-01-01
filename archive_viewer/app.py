"""Read-only, folder-scoped Box viewer. No database or archive copy."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time
from urllib.parse import urlencode
from datetime import datetime

import requests
from flask import Flask, Response, abort, jsonify, request, session, stream_with_context

MEDIA = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
         '.wav': 'audio/wav', '.mp3': 'audio/mpeg', '.m4a': 'audio/mp4', '.pdf': 'application/pdf'}


def closest_image(images, capture):
    """Choose an available frame nearest the actual capture event, with stable ties."""
    by_stem = {Path(image['name']).stem: image for image in images}
    event = capture.get('trigger_event', {})
    candidates = []
    for frame in capture.get('frames', []):
        image = by_stem.get(Path(frame.get('filename') or '').stem)
        if not image or frame.get('state') != 'saved':
            continue
        if (capture.get('clock_id') == event.get('clock_id') and
                isinstance(event.get('clock_ns'), int) and isinstance(frame.get('clock_ns'), int)):
            distance = abs(frame['clock_ns'] - event['clock_ns'])
        else:
            try:
                distance = abs((datetime.fromisoformat(frame['timestamp']) -
                                datetime.fromisoformat(event['timestamp'])).total_seconds())
            except (KeyError, TypeError, ValueError):
                continue
        candidates.append((distance, image['name'], image))
    return min(candidates, key=lambda value: value[:2])[2] if candidates else (images[0] if images else None)


class Box:
    def __init__(self, gateway):
        if not re.fullmatch(r'(https://api\.sprites\.dev|http://sprite\.internal)/v1/gateway/box/[\w-]+', gateway):
            raise ValueError('Expected a Fly Box connector gateway')
        self.gateway = gateway

    def metadata(self, kind, item_id):
        return self.get(f'/2.0/{kind}/{item_id}?fields=id,name,type,size,path_collection')

    def get(self, path):
        response = requests.get(self.gateway + path, timeout=40)
        response.raise_for_status()
        return response.json()

    def items(self, folder_id):
        entries, marker = [], None
        while True:
            params = {'fields': 'id,name,type,size', 'limit': 1000, 'usemarker': 'true'}
            if marker:
                params['marker'] = marker
            data = self.get(f'/2.0/folders/{folder_id}/items?' + urlencode(params))
            entries.extend(data['entries'])
            marker = data.get('next_marker')
            if not marker:
                return entries

    def content(self, file_id, start, end):
        response = requests.get(self.gateway + f'/2.0/files/{file_id}/content',
                                headers={'Range': f'bytes={start}-{end}'}, timeout=60, stream=True)
        response.raise_for_status()
        if response.status_code != 206 or not response.headers.get('Content-Range', '').startswith(f'bytes {start}-'):
            response.close()
            raise ValueError('Box did not honor the requested byte range')
        return response


def create_app(state_dir=None, box=None):
    state = Path(state_dir or os.environ.get('VIEWER_STATE', '/home/sprite/archive-viewer/private'))
    state.mkdir(parents=True, exist_ok=True)
    secret_file = state / 'session.key'
    if not secret_file.exists():
        try:
            with secret_file.open('x') as output:
                output.write(secrets.token_hex(32))
            secret_file.chmod(0o600)
        except FileExistsError:
            pass
    app = Flask(__name__, static_folder='static', static_url_path='/static')
    app.secret_key = secret_file.read_text().strip()
    app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE='Strict', MAX_CONTENT_LENGTH=2048)
    backend = box or Box(os.environ['BOX_GATEWAY_URL'])

    def grant():
        digest = session.get('share', '')
        if not re.fullmatch('[a-f0-9]{64}', digest):
            abort(401)
        try:
            data = json.loads((state / 'shares' / (digest + '.json')).read_text())
        except (OSError, ValueError):
            abort(401)
        if data.get('expires_at', 0) <= time.time():
            abort(401)
        return data

    def checked(kind, item_id):
        access = grant()
        if not re.fullmatch(r'\d+', item_id):
            abort(404)
        item = backend.metadata(kind, item_id)
        ancestry = [entry['id'] for entry in item.get('path_collection', {}).get('entries', [])]
        if item['id'] != access['root_id'] and access['root_id'] not in ancestry:
            abort(404)
        return item, access

    @app.after_request
    def protect(response):
        response.headers.update({'Cache-Control': 'private, no-store', 'Referrer-Policy': 'no-referrer',
            'X-Content-Type-Options': 'nosniff', 'X-Robots-Tag': 'noindex, nofollow, noarchive',
            'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; media-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"})
        return response

    @app.errorhandler(requests.RequestException)
    @app.errorhandler(ValueError)
    def upstream_error(error):
        # Never expose connector addresses or upstream response bodies.
        return jsonify(error='Box is temporarily unavailable. Please try again.'), 502

    @app.get('/')
    def home():
        return app.send_static_file('index.html')

    @app.get('/healthz')
    def health():
        return 'ok'

    @app.post('/api/open')
    def open_share():
        token = (request.get_json(silent=True) or {}).get('token', '')
        if not isinstance(token, str) or not re.fullmatch(r'[\w-]{43}', token):
            abort(401)
        session.clear()
        session['share'] = hashlib.sha256(token.encode()).hexdigest()
        access = grant()
        return jsonify(root_id=access['root_id'], title=access['title'])

    @app.get('/api/access')
    def access():
        data = grant()
        return jsonify(root_id=data['root_id'], title=data['title'])

    @app.get('/api/folders/<item_id>')
    def folder(item_id):
        item, access = checked('folders', item_id)
        ancestors = item.get('path_collection', {}).get('entries', [])
        visible, included = [], False
        for ancestor in ancestors:
            included = included or ancestor['id'] == access['root_id']
            if included:
                visible.append({'id': ancestor['id'], 'name': ancestor['name']})
        entries = [entry for entry in backend.items(item_id) if
                   entry['type'] == 'folder' or Path(entry['name']).suffix.lower() in MEDIA]
        return jsonify(id=item['id'], name=item['name'], ancestors=visible,
                       entries=sorted(entries, key=lambda x: (x['type'] != 'folder', x['name'])))

    @app.route('/api/files/<item_id>', methods=['GET', 'HEAD'])
    def file(item_id):
        item, _ = checked('files', item_id)
        mime = MEDIA.get(Path(item['name']).suffix.lower())
        if not mime:
            abort(404)
        size = item['size']
        start, end, status = 0, size - 1, 200
        byte_range = request.headers.get('Range')
        if byte_range:
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', byte_range)
            if not match or not any(match.groups()) or size == 0:
                return Response(status=416, headers={'Content-Range': f'bytes */{size}'})
            left, right = match.groups()
            if left:
                start = int(left)
                end = min(int(right), end) if right else end
            else:
                start = max(0, size - int(right))
            if start > end or start >= size:
                return Response(status=416, headers={'Content-Range': f'bytes */{size}'})
            status = 206
        headers = {'Content-Type': mime, 'Content-Length': str(max(0, end - start + 1)),
                   'Accept-Ranges': 'bytes'}
        if status == 206:
            headers['Content-Range'] = f'bytes {start}-{end}/{size}'
        if request.method == 'HEAD' or size == 0:
            return Response(status=status, headers=headers)
        # Keep each gateway request under its per-response transfer limit.
        chunk_size = 8 * 1024 * 1024
        first_end = min(end, start + chunk_size - 1)
        first = backend.content(item_id, start, first_end)

        def chunks():
            response = first
            position = start
            try:
                while position <= end:
                    last = min(end, position + chunk_size - 1)
                    with response:
                        yield from response.iter_content(128 * 1024)
                    position = last + 1
                    if position <= end:
                        grant()  # Revocation is checked between large transfer chunks.
                        response = backend.content(item_id, position, min(end, position + chunk_size - 1))
            finally:
                response.close()
        return Response(stream_with_context(chunks()), status=status, headers=headers)

    @app.get('/api/pages/<item_id>')
    def page(item_id):
        item, _ = checked('folders', item_id)
        children = backend.items(item_id)
        folders = {child['name']: child for child in children if child['type'] == 'folder'}
        images = []
        for name in ('previews', 'images'):
            if name not in folders:
                continue
            images = sorted((entry for entry in backend.items(folders[name]['id'])
                             if entry['type'] == 'file' and Path(entry['name']).suffix.lower()
                             in {'.jpg', '.jpeg', '.png'}), key=lambda entry: entry['name'])
            if images:
                break
        capture = {}
        manifest = next((child for child in children if child['type'] == 'file'
                         and child['name'] == 'capture.json'), None)
        if images and manifest and 0 < manifest.get('size', 0) <= 1024 * 1024:
            try:
                with backend.content(manifest['id'], 0, manifest['size'] - 1) as response:
                    value = json.loads(b''.join(response.iter_content(64 * 1024)))
                    if isinstance(value, dict):
                        capture = value
            except (ValueError, requests.RequestException):
                # A missing/in-progress manifest must not hide an uploaded photograph.
                pass
        selected = closest_image(images, capture)
        return jsonify(id=item['id'], name=item['name'], image=(
            {'id': selected['id'], 'name': selected['name']} if selected else None))

    return app
