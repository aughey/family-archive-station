from functools import partial
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

from station.monitor import Handler
from station.results import inventory


class ResultsTests(unittest.TestCase):
    def setup_session(self, folder):
        root = Path(folder)
        page = root/'documents/document-000001/pages/page-000001'
        for name in ('images', 'previews', 'audio'):
            (page/name).mkdir(parents=True)
        (root/'session.json').write_text('{"session_id":"test"}')
        (root/'config.json').write_text('{"private":"configuration"}')
        (page/'page.json').write_text('{"state":"closed_without_capture"}')
        (page/'images/000001.png').write_bytes(b'original')
        (page/'images/000001.json').write_text('{}')
        (page/'previews/000001.jpg').write_bytes(b'preview')
        (page/'previews/000001.json').write_text('{}')
        (page/'images/000002.png').write_bytes(b'in-progress')
        (page/'audio/000001.wav').write_bytes(b'narration')
        (page/'audio/000001.json').write_text('{}')
        (page.parent/'page-000002').mkdir()
        return root

    def test_inventory_preserves_empty_pages_and_only_lists_finalized_assets(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self.setup_session(folder)
            result = inventory(root)
            pages = result['documents'][0]['pages']
            self.assertEqual(len(pages), 2)
            self.assertEqual([asset['name'] for asset in pages[0]['images']], ['000001.png'])
            self.assertTrue(pages[0]['images'][0]['preview_url'].endswith('previews/000001.jpg'))
            self.assertEqual(pages[0]['audio'][0]['name'], '000001.wav')
            self.assertEqual(pages[1]['images'], [])
            self.assertIsNone(pages[1]['metadata'])
            (root/'documents/document-000001/pages/page-000002/page.json').write_text('{')
            self.assertIsNone(inventory(root)['documents'][0]['pages'][1]['metadata']['value'])

    def test_http_results_assets_and_existing_status(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self.setup_session(folder)
            (root/'monitor/status').mkdir(parents=True)
            (root/'monitor/status/session.json').write_text('{"state":"stopped"}')
            (root/'.http-probe').write_bytes(b'ready')
            if os.name != 'nt':
                (root/'monitor/.http-probe').symlink_to('../.http-probe')
                (root/'monitor/latest.jpg').symlink_to('../documents/document-000001/pages/page-000001/previews/000001.jpg')
            else:
                (root/'monitor/.http-probe').write_bytes(b'ready')
                (root/'monitor/latest.jpg').write_bytes(b'preview')
            ui = root/'ui'
            ui.mkdir()
            (ui/'index.html').write_text('viewer')
            server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, session=root, directory=str(ui)))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}/'
            try:
                with urlopen(base+'archive/index.json') as response:
                    result = json.load(response)
                image = result['documents'][0]['pages'][0]['images'][0]['url']
                with urlopen(base+image) as response:
                    self.assertEqual(response.read(), b'original')
                with urlopen(base+'status/session.json') as response:
                    self.assertEqual(json.load(response)['state'], 'stopped')
                with urlopen(base+'.http-probe') as response:
                    self.assertEqual(response.read(), b'ready')
                with urlopen(base+'latest.jpg') as response:
                    self.assertEqual(response.read(), b'preview')
                with urlopen(base) as response:
                    self.assertEqual(response.read(), b'viewer')
                for path in ('archive/files/documents/%2e%2e/config.json',
                             'archive/files/../config.json', 'archive/files/documents/'):
                    with self.assertRaises(HTTPError) as error:
                        urlopen(base+path)
                    self.assertEqual(error.exception.code, 404)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == '__main__':
    unittest.main()
