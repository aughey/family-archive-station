import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest

from archive_viewer.app import closest_image, create_app


class Stream:
    def __init__(self, data): self.data = data
    def __enter__(self): return self
    def __exit__(self, *args): self.close()
    def close(self): pass
    def iter_content(self, size): yield self.data


class FakeBox:
    def metadata(self, kind, item_id):
        return {'id': item_id, 'name': 'voice.wav' if kind == 'files' else 'Folder', 'size': 10,
                'path_collection': {'entries': [{'id': '100' if item_id != '999' else '900', 'name': 'Archive'}]}}
    def items(self, item_id):
        return [{'id': '200', 'name': 'page-000001', 'type': 'folder'},
                {'id': '300', 'name': 'voice.wav', 'type': 'file'},
                {'id': '400', 'name': 'config.json', 'type': 'file'}]
    def content(self, item_id, start, end): return Stream(b'0123456789'[start:end+1])


class ViewerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.state = Path(self.temp.name)
        (self.state / 'shares').mkdir()
        self.token = 'a' * 43
        self.record = self.state / 'shares' / (hashlib.sha256(self.token.encode()).hexdigest() + '.json')
        self.record.write_text(json.dumps({'root_id': '100', 'title': 'Family', 'expires_at': time.time()+100}))
        self.client = create_app(self.state, FakeBox()).test_client()
    def tearDown(self): self.temp.cleanup()
    def login(self):
        return self.client.post('/api/open', json={'token': self.token}, base_url='https://localhost')
    def get(self, path, **kwargs): return self.client.get(path, base_url='https://localhost', **kwargs)
    def test_protected_endpoints_and_bad_token(self):
        for path in ['/api/access', '/api/folders/100', '/api/files/300', '/api/pages/200']:
            self.assertEqual(self.get(path).status_code, 401)
        self.assertEqual(self.client.post('/api/open', json={'token': 'b'*43}).status_code, 401)
        self.assertEqual(self.get('/private/session.key').status_code, 404)
    def test_folder_scope(self):
        self.assertEqual(self.login().status_code, 200)
        data = self.get('/api/folders/200').json
        self.assertEqual(len(data['entries']), 2)
        self.assertEqual(self.get('/api/folders/999').status_code, 404)
        self.assertEqual(self.get('/api/files/999').status_code, 404)
        self.assertEqual(self.get('/api/pages/999').status_code, 404)
    def test_revocation_and_expiry(self):
        self.login()
        original = self.record.read_text()
        self.record.unlink()
        self.assertEqual(self.get('/api/access').status_code, 401)
        expired = json.loads(original); expired['expires_at'] = time.time()-1
        self.record.write_text(json.dumps(expired))
        self.assertEqual(self.get('/api/folders/100').status_code, 401)
    def test_audio_ranges_and_headers(self):
        self.login()
        for value, expected in [('bytes=2-4', b'234'), ('bytes=-3', b'789'), ('bytes=7-', b'789')]:
            response = self.get('/api/files/300', headers={'Range': value})
            self.assertEqual(response.status_code, 206)
            self.assertEqual(response.data, expected)
            self.assertIn('no-store', response.headers['Cache-Control'])
        self.assertEqual(self.get('/api/files/300', headers={'Range': 'bytes=100-'}).status_code, 416)
        self.assertEqual(self.get('/api/files/300').data, b'0123456789')

    def test_page_image_and_manifest_are_read_internally(self):
        class PageBox(FakeBox):
            def metadata(self, kind, item_id):
                data = super().metadata(kind, item_id)
                if item_id == '203':
                    data['name'] = 'capture.json'
                return data
            def items(self, item_id):
                if item_id == '200':
                    return [{'id': '201', 'name': 'previews', 'type': 'folder'},
                            {'id': '202', 'name': 'audio', 'type': 'folder'},
                            {'id': '203', 'name': 'capture.json', 'type': 'file', 'size': 1}]
                if item_id == '201':
                    return [{'id': '301', 'name': '000001.jpg', 'type': 'file'},
                            {'id': '302', 'name': '000002.jpg', 'type': 'file'}]
                raise AssertionError('Narration must not be fetched')
            def content(self, item_id, start, end):
                manifest = {'clock_id': 'clock', 'trigger_event': {'clock_id':'clock', 'clock_ns':100},
                            'frames': [{'filename':'images/000001.png','clock_ns':90,'state':'saved'},
                                       {'filename':'images/000002.png','clock_ns':101,'state':'saved'}]}
                return Stream(json.dumps(manifest).encode())
        self.client = create_app(self.state, PageBox()).test_client()
        self.login()
        result = self.get('/api/pages/200')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json['image']['id'], '302')
        self.assertNotIn('audio', result.json)
        self.assertEqual(self.get('/api/files/203').status_code, 404)

    def test_closest_frame_uses_timestamp_fallback_and_available_frames(self):
        images = [{'id':'1', 'name':'000001.jpg'}, {'id':'2', 'name':'000002.jpg'}]
        capture = {'trigger_event': {'timestamp':'2026-12-30T22:02:49+00:00'}, 'frames':[
            {'filename':'images/000001.png','timestamp':'2026-12-30T22:02:48+00:00','state':'saved'},
            {'filename':'images/000002.png','timestamp':'2026-12-30T22:02:49.01+00:00','state':'saved'},
            {'filename':'images/000003.png','timestamp':'2026-12-30T22:02:49+00:00','state':'saved'}]}
        self.assertEqual(closest_image(images, capture)['id'], '2')
        self.assertEqual(closest_image(images[:1], capture)['id'], '1')
        self.assertEqual(closest_image(images, {})['id'], '1')
        self.assertIsNone(closest_image([], capture))


if __name__ == '__main__': unittest.main()
