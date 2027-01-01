import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave
import urllib.error

from hackmas import batch
from hackmas import catalog
from hackmas import finish_batch
from hackmas import provenance
from hackmas import repair_document


class BatchTests(unittest.TestCase):
    def test_finalized_output_cannot_repeat_processing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            batch.save(root/'final-box-receipt.json', {'verified': True})
            batch.save(root/'status.json', {'phase': 'complete'})
            with patch('hackmas.batch.Box') as box, patch('hackmas.batch.subprocess.run') as model:
                batch.work(root/'missing-manifest.json', root/'missing-state.json', root)
                box.assert_not_called()
                model.assert_not_called()
            self.assertFalse((root/'source-manifest.json').exists())

    def test_allowance_error_stops_queued_model_requests(self):
        import subprocess
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            pages=[{'page': f'documents/document-{n:06}/pages/page-000001', 'assets': [],
                    'warnings': [], 'capture_reasons': []} for n in range(1,5)]
            batch.save(root/'manifest.json', {'collection': 'test', 'session': 's', 'box_root_id': '1',
                                              'session_outcome': 'complete', 'pages': pages})
            batch.save(root/'state.json', {'box_gateway_url': 'gateway', 'box_folder_id': '1'})
            denied=subprocess.CompletedProcess([], 1, stdout='', stderr='ERROR: You have hit your usage limit.')
            with patch('hackmas.batch.subprocess.run', return_value=denied) as model, patch('hackmas.box_publish.publish', return_value={'verified': True}):
                batch.work(root/'manifest.json', root/'state.json', root/'output')
            self.assertLessEqual(model.call_count, 2)
            status=json.loads((root/'output/status.json').read_text(encoding='utf-8'))
            self.assertEqual(len(status['errors']), 4)
            self.assertTrue(all(e['type']=='ModelAllowanceExceeded' for e in status['errors']))

    def test_document_repair_requires_cached_narration_before_work(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            batch.save(root / 'manifest.json', {'pages': [{'page': 'documents/document-000015/pages/page-000001',
                'assets': [{'kind': 'audio', 'sha256': 'missing'}]}]})
            with patch('hackmas.repair_document.work') as work:
                with self.assertRaisesRegex(ValueError, 'cached'):
                    repair_document.repair('document-000015', root / 'main', root / 'repair', root / 'manifest.json', root / 'state.json')
                work.assert_not_called()

    def test_final_bundle_is_replayable_without_republishing_or_reindexing(self):
        with tempfile.TemporaryDirectory() as temp:
            root, extra = Path(temp) / 'main', Path(temp) / 'extra'
            (root / 'transcripts').mkdir(parents=True)
            (extra / 'transcripts').mkdir(parents=True)
            batch.save(root / 'source-manifest.json', {'collection': 'test', 'session': 's',
                'session_outcome': 'complete', 'pages': [{'page': 'unassigned/audio', 'assets': [
                    {'kind': 'audio', 'sha256': 'hash', 'path': 'a.wav', 'seconds': 1}],
                    'warnings': [], 'capture_reasons': []}]})
            batch.save(root / 'transcripts/hash.json', {'sha256': 'hash', 'truncated': False,
                'processed_seconds': 1, 'transcript': 'café', 'words': []})
            batch.save(root / 'status.json', {'phase': 'complete', 'errors': []})
            batch.save(extra / 'source-manifest.json', {'pages': []})
            (root / 'collection-brief.md').write_text('Fixture brief', encoding='utf-8')
            state = Path(temp) / 'state.json'
            batch.save(state, {'box_gateway_url': 'gateway', 'box_folder_id': '123', 'pinecone_gateway_url': 'gateway'})
            def receipt(gateway, folder, bundle):
                return {'sha256': batch.digest(bundle), 'file_id': '456', 'verified': True}
            with patch('hackmas.finish_batch.publish', side_effect=receipt) as publish, patch('hackmas.finish_batch.pinecone') as index:
                finish_batch.finish(root, extra, state)
                first_hash = batch.digest(root / 'box1-folder1-social-research.zip')
                finish_batch.finish(root, extra, state)
                self.assertEqual(batch.digest(root / 'box1-folder1-social-research.zip'), first_hash)
                self.assertEqual(publish.call_count, 1)
                self.assertEqual(index.call_count, 1)

    def test_provenance_requires_matching_original_and_decoded_pixels(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('prepare_fixture', Path(__file__).resolve().parents[1] / 'tests/test_prepare_capture.py')
        fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, stage = root / 'session', root / 'stage'
            source.mkdir()
            stage.mkdir()
            (source / 'image.png').write_bytes(fixture.image())
            _, record = fixture.prepare.prepare_one(source, stage, 'image.png', None, 6)
            batch.save(root / 'manifest.json', {'session': 'session', 'pages': [{'assets': [
                {'path': 'image.png', 'sha256': record['source_sha256'], 'bytes': record['source_bytes'], 'kind': 'image'}]}]})
            batch.save(root / 'provenance.json', {'files': {'session/image.png': record}})
            provenance.bind(source, root / 'manifest.json', root / 'provenance.json', root / 'bound.json')
            asset = json.loads((root / 'bound.json').read_text(encoding='utf-8'))['pages'][0]['assets'][0]
            self.assertEqual(asset['box_sha256'], batch.digest(stage / 'image.png'))
            self.assertEqual(asset['decoded_idat_sha256'], record['decoded_idat_sha256'])
            record['decoded_idat_sha256'] = 'invalid'
            batch.save(root / 'provenance.json', {'files': {'session/image.png': record}})
            with self.assertRaisesRegex(ValueError, 'decompressed content'):
                provenance.bind(source, root / 'manifest.json', root / 'provenance.json', root / 'bad.json')

    def test_final_audit_refuses_missing_transcripts_before_publication(self):
        with tempfile.TemporaryDirectory() as temp:
            root, extra = Path(temp) / 'main', Path(temp) / 'extra'
            (root / 'transcripts').mkdir(parents=True)
            (extra / 'transcripts').mkdir(parents=True)
            batch.save(root / 'source-manifest.json', {'collection': 'test', 'session': 's',
                'session_outcome': 'complete', 'pages': [{'page': 'unassigned/audio', 'assets': [
                    {'kind': 'audio', 'sha256': 'missing', 'path': 'a.wav', 'seconds': 1}],
                    'warnings': [], 'capture_reasons': []}]})
            initial_hash = batch.digest(root / 'source-manifest.json')
            batch.save(root / 'status.json', {'phase': 'partial', 'errors': []})
            batch.save(extra / 'source-manifest.json', {'pages': []})
            state = Path(temp) / 'state.json'
            batch.save(state, {})
            with patch('hackmas.finish_batch.publish') as publish:
                with self.assertRaisesRegex(ValueError, 'incomplete work'):
                    finish_batch.finish(root, extra, state)
                publish.assert_not_called()
            self.assertEqual(batch.digest(root / 'page-source-manifest.json'), initial_hash)
            self.assertEqual(json.loads((root / 'status.json').read_text(encoding='utf-8'))['phase'], 'partial')

    def test_retry_only_transient_http_errors(self):
        with patch('hackmas.batch.time.sleep') as sleep:
            operation = unittest.mock.Mock(side_effect=[urllib.error.HTTPError('x', 429, 'limit', {}, None), 'ok'])
            self.assertEqual(batch.retry(operation), 'ok')
            self.assertEqual(sleep.call_count, 1)
            operation = unittest.mock.Mock(side_effect=urllib.error.HTTPError('x', 403, 'denied', {}, None))
            with self.assertRaises(urllib.error.HTTPError):
                batch.retry(operation)
            self.assertEqual(operation.call_count, 1)

    def test_selection_preserves_narration_only_pages_and_hashes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'session'
            pages = []
            for number in (1, 2):
                page = root / f'documents/document-000001/pages/page-{number:06}'
                (page / 'audio').mkdir(parents=True)
                (page / 'page.json').write_text('{}')
                audio = page / 'audio/000001.wav'
                with wave.open(str(audio), 'wb') as stream:
                    stream.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
                    stream.writeframes(b'\0' * 16000)
                audio.with_suffix('.json').write_text('{}')
                pages.append(page)
            (root / 'session.json').write_text('{"outcome":"complete_with_errors"}')
            images = pages[0] / 'images'
            images.mkdir()
            frames = []
            for name, clock in [('000001.png', 90), ('000002.png', 101), ('000003.png', 120)]:
                image = images / name
                image.write_bytes(name.encode())
                image.with_suffix('.json').write_text('{}')
                frames.append({'filename': image.relative_to(root).as_posix(), 'clock_ns': clock})
            (pages[0] / 'capture.json').write_text(json.dumps({'trigger_event': {'clock_ns': 100},
                                                            'frames': frames, 'complete': False}))
            output = Path(temp) / 'manifest.json'
            batch.prepare(root, output)
            result = json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual(len(result['pages']), 2)
            selected = [a for a in result['pages'][0]['assets'] if a['kind'] == 'image']
            self.assertEqual(len(selected), 1)
            self.assertTrue(selected[0]['path'].endswith('000002.png'))
            self.assertEqual(selected[0]['sha256'], hashlib.sha256(b'000002.png').hexdigest())
            self.assertEqual(result['pages'][1]['assets'][0]['seconds'], 1)
            self.assertEqual(len(result['pages'][1]['assets']), 1)
            self.assertIn('No finalized page photograph', result['pages'][1]['warnings'])
            with self.assertRaises(ValueError):
                batch.prepare(root, output)

    def test_box_marker_pagination_and_cached_resolution(self):
        box = batch.Box('https://example.invalid')
        responses = [json.dumps({'entries': [{'name': 'a', 'id': '2', 'type': 'file'}],
                                 'next_marker': 'next'}).encode(),
                     json.dumps({'entries': [{'name': 'b', 'id': '3', 'type': 'file'}]}).encode()]
        with patch.object(box, 'call', side_effect=responses) as call:
            self.assertEqual(box.resolve('1', 'b')['id'], '3')
            self.assertEqual(box.resolve('1', 'a')['id'], '2')
            self.assertEqual(call.call_count, 2)
            self.assertIn('marker=next', call.call_args_list[1].args[0])

    def test_catalog_keeps_pending_pages_and_escapes_formulas(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'documents').mkdir()
            (root / 'transcripts').mkdir()
            batch.save(root / 'source-manifest.json', {'collection': 'test', 'session': 's',
                'session_outcome': 'complete_with_errors', 'pages': [{'page': 'p', 'assets': [
                    {'kind': 'audio', 'sha256': 'hash', 'path': 'audio.wav', 'seconds': 1}],
                    'warnings': ['missing image'], 'capture_reasons': []}]})
            batch.save(root / 'transcripts/hash.json', {'transcript': '=unsafe() “café”', 'words': [{'confidence': 0.2}]})
            result = catalog.build(root)
            self.assertEqual(result, {'pages': 1, 'analyzed_pages': 0, 'story_candidates': 0})
            import csv
            with (root / 'page-catalog.csv').open(encoding='utf-8-sig') as stream:
                row = next(csv.DictReader(stream))
            self.assertEqual(row['narration_transcript'], "'=unsafe() “café”")
            self.assertEqual(row['analysis_status'], 'pending')
            self.assertEqual(row['low_confidence_words'], '1')


if __name__ == '__main__':
    unittest.main()
