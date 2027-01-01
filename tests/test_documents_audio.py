from array import array
import json
from pathlib import Path
import tempfile
import unittest
import wave
from unittest.mock import patch

from station.audio import PageAudioWriter
from station.burst import CaptureClock
from station.documents import DocumentSession


def context(document, page):
    return dict(document_id=f'document-{document:06}', page_id=f'page-{page:06}',
                directory=f'documents/document-{document:06}/pages/page-{page:06}')


class DocumentAudioTests(unittest.TestCase):
    def config(self):
        return dict(durable=False, documents=dict(enabled=True, portrait_rotation_degrees=90),
                    audio=dict(sample_rate_hz=1000, segment_seconds=60, writer_delay_ms=0))

    def event(self, code, sequence):
        return dict(sequence=sequence, key_code=code, event='pressed', timestamp='test')

    def test_calibrated_rotations_match_targets_and_saved_page_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = self.config()
            config['documents'].update(landscape_rotation_degrees=180, portrait_rotation_degrees=270)
            documents = DocumentSession(root, config, CaptureClock(), lambda *args: None, self.fail)
            try:
                documents.handle(self.event(82, 1), 1_000_000_000)
                for page, code, angle in ((1, 79, 180), (2, 80, 270)):
                    target = documents.handle(self.event(code, page+1), (page+1)*1_000_000_000)
                    self.assertEqual(target['rotation_degrees'], angle)
                    saved = json.loads((root/target['directory']/'page.json').read_text())
                    self.assertEqual(saved['rotation_degrees'], angle)
            finally:
                documents.close(4_000_000_000)

    def test_actions_capture_current_page_then_advance_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            boundaries, errors = [], []
            documents = DocumentSession(root, self.config(), CaptureClock(), lambda target, stamp: boundaries.append((target, stamp)), errors.append)
            self.assertIsNone(documents.handle(self.event(82, 1), 1_000_000_000))
            first = documents.handle(self.event(79, 2), 2_000_000_000)
            self.assertEqual((first['document_id'], first['page_id'], first['rotation_degrees']), ('document-000001', 'page-000001', 0))
            second = documents.handle(self.event(80, 3), 3_000_000_000)
            self.assertEqual((second['page_id'], second['rotation_degrees']), ('page-000002', 90))
            self.assertEqual(documents.metrics()['current_page_number'], 3)
            documents.handle(self.event(82, 4), 4_000_000_000)
            self.assertEqual([(target['document_id'], target['page_id']) for target, _ in boundaries],
                             [('document-000001', 'page-000001'), ('document-000001', 'page-000002'),
                              ('document-000001', 'page-000003'), ('document-000002', 'page-000001')])
            documents.close(5_000_000_000)
            self.assertTrue(boundaries[-1][0]['discard_previous'])
            document = json.loads((root/'documents/document-000001/document.json').read_text(encoding='utf-8'))
            self.assertEqual(document['page_count'], 2)
            self.assertFalse((root/context(2, 1)['directory']).exists())
            self.assertEqual(errors, [])

    def test_pcm_splits_on_sample_boundaries_without_loss_or_duplication(self):
        with tempfile.TemporaryDirectory() as folder:
            root, errors = Path(folder), []
            writer = PageAudioWriter(root, self.config(), CaptureClock(), errors.append)
            writer.boundary(context(1, 1), 250_000_000)
            writer.boundary(context(1, 2), 750_000_000)
            writer.boundary(context(1, 3), 1_000_000_000)
            original = array('h', range(1000))
            writer.block(0, 0, original.tobytes())
            writer.close()
            paths = [root/'unassigned/audio/000001.wav']+[root/context(1, p)['directory']/'audio/000001.wav' for p in (1, 2, 3)]
            combined, counts = array('h'), []
            for path in paths:
                with wave.open(str(path)) as recording:
                    counts.append(recording.getnframes())
                    combined.frombytes(recording.readframes(recording.getnframes()))
            self.assertEqual(counts, [250, 500, 250, 0])
            self.assertEqual(combined, original)
            self.assertEqual(errors, [])
            last = json.loads(paths[-1].with_suffix('.json').read_text())
            self.assertEqual(last['page_id'], 'page-000003')

    def test_new_document_and_shutdown_discard_uncaptured_pages_with_delayed_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            root, errors = Path(folder), []
            clock = CaptureClock()
            writer = PageAudioWriter(root, self.config(), clock, errors.append)
            documents = DocumentSession(root, self.config(), clock, writer.boundary, errors.append)
            documents.handle(self.event(82, 1), 100_000_000)
            documents.handle(self.event(79, 2), 400_000_000)
            documents.handle(self.event(82, 3), 800_000_000)
            writer.block(0, 0, array('h', range(1000)).tobytes())
            writer.close(discard_pending=True)
            documents.close(1_000_000_000)
            path = root/context(1,1)['directory']/'audio/000001.wav'
            with wave.open(str(path)) as recording:
                self.assertEqual(recording.getnframes(), 300)
                samples = array('h')
                samples.frombytes(recording.readframes(300))
                self.assertEqual(samples, array('h', range(100, 400)))
            for document, page in ((1,2), (2,1)):
                self.assertFalse((root/context(document,page)['directory']).exists())
            for document, count in ((1,1), (2,0)):
                metadata = json.loads((root/f'documents/document-{document:06}/document.json').read_text(encoding='utf-8'))
                self.assertEqual(metadata['page_count'], count)
            self.assertEqual(writer.finalized_samples, 400)  # unassigned + captured
            self.assertEqual(writer.finalized, 2)
            self.assertEqual(errors, [])

    def test_rotation_discards_all_pending_segments_after_audio_already_written(self):
        with tempfile.TemporaryDirectory() as folder:
            root, errors = Path(folder), []
            clock = CaptureClock()
            writer = PageAudioWriter(root, self.config(), clock, errors.append)
            writer.limit = 100  # exercise already finalized segments of a pending page
            documents = DocumentSession(root, self.config(), clock, writer.boundary, errors.append)
            documents.handle(self.event(82, 1), 0)
            writer.block(0, 0, bytes(400))
            pending = root/context(1,1)['directory']
            self.assertEqual(len(list((pending/'audio').glob('*.wav'))), 2)
            documents.handle(self.event(82, 2), 200_000_000)
            documents.handle(self.event(82, 3), 200_000_000)
            # Draining queued boundaries must also delete an empty pending page.
            writer.close(discard_pending=True)
            documents.close(200_000_000)
            self.assertEqual(list(root.glob('documents/document-*/pages/page-*')), [])
            self.assertEqual(writer.finalized, 0)
            self.assertEqual(writer.finalized_samples, 0)
            self.assertEqual(writer.finalized_bytes, 0)
            self.assertEqual(errors, [])

    def test_captured_page_survives_shutdown_with_empty_next_page(self):
        with tempfile.TemporaryDirectory() as folder:
            root, errors = Path(folder), []
            clock = CaptureClock()
            writer = PageAudioWriter(root, self.config(), clock, errors.append)
            documents = DocumentSession(root, self.config(), clock, writer.boundary, errors.append)
            documents.handle(self.event(82, 1), 0)
            target = documents.handle(self.event(80, 2), 0)
            # A requested capture is evidence even when no image or PCM arrived.
            writer.close(discard_pending=True)
            documents.close(0)
            captured = root/target['directory']
            self.assertEqual(json.loads((captured/'page.json').read_text(encoding='utf-8'))['state'], 'capture_requested')
            with wave.open(str(captured/'audio/000001.wav')) as recording:
                self.assertEqual(recording.getnframes(), 0)
            self.assertFalse((root/context(1,2)['directory']).exists())
            self.assertEqual(errors, [])

    def test_input_before_document_is_logged_and_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root, errors = Path(folder), []
            documents = DocumentSession(root, self.config(), CaptureClock(), lambda *args: self.fail('unexpected audio page'), errors.append)
            self.assertIsNone(documents.handle(self.event(79, 1), 0))
            self.assertTrue(errors)
            documents.close(1)

    def test_native_library_rejects_invalid_config_without_opening_microphone(self):
        from station.audio import NativeInput, library_path
        if not library_path().exists():
            self.skipTest('requires built in-process audio library')
        with self.assertRaisesRegex(RuntimeError, 'invalid audio queue or sample rate'):
            NativeInput(dict(device=None, sample_rate_hz=0, queue_blocks=2, segment_seconds=60, writer_delay_ms=0))

    def test_broadcast_precedes_metadata_io_and_status_does_not_block(self):
        import threading
        import time
        with tempfile.TemporaryDirectory() as folder:
            root, boundaries, captures = Path(folder), [], []
            documents = DocumentSession(root, self.config(), CaptureClock(),
                lambda target, stamp: boundaries.append((target,stamp)), self.fail,
                lambda event, stamp, target: captures.append((event,stamp,target)))
            documents.handle(self.event(82, 1), 1_000_000_000)
            entered, release = threading.Event(), threading.Event()
            close_page = documents._close_page
            def delayed(*args, **kwargs):
                entered.set()
                release.wait(3)
                close_page(*args, **kwargs)
            with patch.object(documents, '_close_page', side_effect=delayed):
                worker = threading.Thread(target=lambda: documents.handle(self.event(79,2), 2_000_000_000))
                worker.start()
                try:
                    self.assertTrue(entered.wait(2))
                    self.assertEqual(captures[0][2]['page_id'], 'page-000001')
                    self.assertEqual(boundaries[-1][0]['page_id'], 'page-000002')
                    start = time.monotonic()
                    documents.metrics()
                    self.assertLess(time.monotonic()-start, .2)
                finally:
                    release.set()
                    worker.join(timeout=4)
            documents.close(3_000_000_000)


if __name__ == '__main__':
    unittest.main()
