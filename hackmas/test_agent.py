import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import io
import wave

from hackmas.agent import inventory, run, transcribe, validate_gateway


class ArchiveAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'session'
        self.page = self.root / 'documents/document-000001/pages/page-000001'
        self.page.mkdir(parents=True)
        (self.page / 'page.json').write_text('{"state":"closed_without_capture"}')

    def test_inventory_excludes_unpublished_audio_and_retains_empty_page(self):
        audio = self.page / 'audio'
        audio.mkdir()
        (audio / '000001.wav').write_bytes(b'not finalized')
        report = inventory(self.root)
        self.assertEqual(len(report['pages']), 1)
        self.assertEqual(report['pages'][0]['audio'], [])
        self.assertIn('No finalized page photograph', report['pages'][0]['warnings'])

    def test_output_cannot_modify_source_or_overwrite_previous_run(self):
        before = (self.page / 'page.json').read_bytes()
        with self.assertRaises(ValueError):
            run(self.root, self.root / 'analysis')
        run(self.root, self.base / 'results')
        with self.assertRaises(FileExistsError):
            run(self.root, self.base / 'results')
        self.assertEqual(before, (self.page / 'page.json').read_bytes())

    def test_gateway_rejects_direct_provider_and_url_credentials(self):
        for url in ['https://api.deepgram.com', 'http://example.com/v1/gateway/deepgram/x',
                    'https://user:pass@api.sprites.dev/v1/gateway/deepgram/x',
                    'https://api.sprites.dev/v1/gateway/deepgram/x?key=secret']:
            with self.assertRaises(ValueError):
                validate_gateway(url)

    def test_chunk_timestamps_and_time_limit(self):
        audio = self.base / 'sample.wav'
        with wave.open(str(audio), 'wb') as wav:
            wav.setparams((1, 2, 8, 0, 'NONE', 'not compressed'))
            wav.writeframes(b'\x00\x00' * 8 * 125)
        requests = []

        class Opener:
            def open(self, request, timeout):
                requests.append(request)
                return io.BytesIO(json.dumps({'results': {'channels': [{'alternatives': [{
                    'transcript': 'Test narration.', 'words': [{'start': 0, 'end': 1, 'word': 'Test'}]
                }]}]}}).encode())

        with patch('hackmas.agent.urllib.request.build_opener', return_value=Opener()):
            result = transcribe(audio, 'https://api.sprites.dev/v1/gateway/deepgram/conn_test', 1.5)
        self.assertEqual(len(requests), 2)
        self.assertEqual(result['words'][1]['start'], 60)
        self.assertEqual(result['processed_seconds'], 90)
        self.assertTrue(result['truncated'])
        self.assertIsNone(requests[0].get_header('Authorization'))
        self.assertTrue(all(len(r.data) < 16 * 1024 * 1024 for r in requests))

    def test_symlink_outside_session_is_not_uploaded(self):
        audio = self.page / 'audio'
        audio.mkdir()
        outside = self.base / 'private.wav'
        outside.write_bytes(b'private')
        try:
            (audio / '000001.wav').symlink_to(outside)
        except OSError:
            self.skipTest('Symlink creation unavailable on this host')
        (audio / '000001.json').write_text('{}')
        self.assertEqual(inventory(self.root)['pages'][0]['audio'], [])


if __name__ == '__main__':
    unittest.main()
