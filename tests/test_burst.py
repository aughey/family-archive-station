import json
from pathlib import Path
import tempfile
import unittest

from station.burst import BurstBuffer, CaptureClock, validate


class Pixels:
    nbytes = 100
    def close(self):
        pass


class BurstTests(unittest.TestCase):
    def setup_buffer(self, root, budget=10000, accept=True):
        config = dict(durable=False, camera=dict(pre_trigger_seconds=.5, post_trigger_seconds=.5, burst_buffer_bytes=budget), monitor=dict(preview_fps=10))
        queued, errors = [], []
        def enqueue(frame):
            queued.append(frame.sequence)
            return accept
        buffer = BurstBuffer(root, config, CaptureClock(), enqueue, errors.append)
        return buffer, queued, errors

    def add(self, buffer, number, seconds):
        buffer.add(number, round(seconds*1e9), str(seconds), Pixels(), {})

    def event(self, sequence=1):
        return dict(sequence=sequence, key_code=96, event='pressed', timestamp='test')

    def test_exact_pre_and_post_window_and_no_idle_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            b, queued, errors = self.setup_buffer(root)
            for n in range(11):
                self.add(b, n+1, n/10)
            self.assertEqual(queued, [])
            b.trigger(self.event(), 1_000_000_000)
            for n in range(11,17):
                self.add(b, n+1, n/10)
            self.assertEqual(queued, list(range(6,16)))
            self.assertFalse((root/'captures/000001.json').exists())
            for n in queued:
                b.saved(n, f'{n:06}.png')
            manifest = json.loads((root/'captures/000001.json').read_text())
            self.assertTrue(manifest['complete'])
            self.assertEqual([f['clock_ns'] for f in manifest['frames']], list(range(500_000_000,1_400_000_001,100_000_000)))
            self.assertEqual(errors, [])
            b.close()

    def test_overlapping_captures_save_each_frame_once(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            b, queued, errors = self.setup_buffer(root)
            for n in range(11):
                self.add(b, n+1, n/10)
            b.trigger(self.event(), 1_000_000_000)
            for n in range(11,13):
                self.add(b, n+1, n/10)
            # Some overlapping frames may already have finished writing.
            for n in list(queued):
                b.saved(n, f'{n:06}.png')
            b.trigger(self.event(2), 1_200_000_000)
            for n in range(13,19):
                self.add(b, n+1, n/10)
            for n in list(b.pending):
                b.saved(n, f'{n:06}.png')
            self.assertEqual(len(queued), len(set(queued)))
            first = json.loads((root/'captures/000001.json').read_text())
            second = json.loads((root/'captures/000002.json').read_text())
            self.assertTrue(first['complete'] and second['complete'])
            self.assertTrue(set(f['filename'] for f in first['frames']) & set(f['filename'] for f in second['frames']))
            self.assertEqual(errors, [])
            b.close()

    def test_startup_and_shutdown_partial_windows_are_explicit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            b, queued, errors = self.setup_buffer(root)
            self.add(b, 1, 1.0)
            b.trigger(self.event(), 1_100_000_000)
            b.finish_collection()
            b.saved(1, '000001.png')
            m = json.loads((root/'captures/000001.json').read_text())
            self.assertFalse(m['complete'])
            self.assertTrue(any('history' in r for r in m['reasons']))
            self.assertTrue(any('stopped' in r for r in m['reasons']))
            self.assertTrue(errors)
            b.close()

    def test_budget_and_encoder_failure_are_bounded_and_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            b, _, errors = self.setup_buffer(root, budget=300)
            for n in range(11):
                self.add(b, n+1, n/10)
            self.assertLessEqual(b.used, 300)
            self.assertFalse(b.metrics()['armed'])
            b.trigger(self.event(), 1_000_000_000)
            for n in range(11,17):
                self.add(b, n+1, n/10)
                self.assertLessEqual(b.used, 300)
            b.close()  # unsaved queued frames model an encoder failure
            m = json.loads((root/'captures/000001.json').read_text())
            self.assertFalse(m['complete'])
            self.assertTrue(any(f['state']=='missing' for f in m['frames']))
            self.assertGreater(b.overruns, 0)
            self.assertEqual(b.used, 0)
            self.assertTrue(errors)

    def test_queue_rejection_does_not_claim_a_saved_window(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            b, _, errors = self.setup_buffer(root, accept=False)
            for n in range(11):
                self.add(b, n+1, n/10)
            b.trigger(self.event(), 1_000_000_000)
            for n in range(11,17):
                self.add(b, n+1, n/10)
            self.assertFalse(json.loads((root/'captures/000001.json').read_text())['complete'])
            self.assertTrue(errors)
            b.close()

    def test_validation_rejects_insufficient_full_resolution_history(self):
        camera = dict(capture_mode='triggered', width=4056, height=3040, burst_buffer_bytes=1_000_000)
        with self.assertRaisesRegex(ValueError, 'at least'):
            validate(camera, dict(enabled=True, key_codes=[96]), dict(live_preview=True, preview_fps=8))
        camera['burst_buffer_bytes'] = 512*1024*1024
        validate(camera, dict(enabled=True, key_codes=[96]), dict(live_preview=True, preview_fps=8))

    def test_high_rate_capture_never_saves_more_than_five_each_side(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            b, queued, errors = self.setup_buffer(root)
            for n in range(21):
                self.add(b, n+1, n/20)
            b.trigger(self.event(), 1_000_000_000)
            for n in range(21,32):
                self.add(b, n+1, n/20)
            for number in queued:
                b.saved(number, f'{number:06}.png')
            manifest = json.loads((root/'captures/000001.json').read_text())
            self.assertTrue(manifest['complete'], manifest['reasons'])
            self.assertEqual(len(manifest['frames']), 10)
            self.assertEqual(sum(f['clock_ns'] < 1_000_000_000 for f in manifest['frames']), 5)
            self.assertEqual(sum(f['clock_ns'] >= 1_000_000_000 for f in manifest['frames']), 5)
            self.assertTrue(manifest['frame_cap_applied'])
            self.assertEqual(errors, [])
            b.close()

    def test_overlapping_pages_have_independent_oriented_save_jobs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            b, queued, errors = self.setup_buffer(root)
            first = dict(directory='documents/doc/pages/p1', rotation_degrees=0)
            second = dict(directory='documents/doc/pages/p2', rotation_degrees=90)
            for target in (first,second):
                (root/target['directory']).mkdir(parents=True)
            for n in range(11):
                self.add(b, n+1, n/10)
            b.trigger(self.event(), 1_000_000_000, first)
            self.add(b, 12, 1.1)
            b.trigger(self.event(2), 1_100_000_000, second)
            for n in range(12,18):
                self.add(b, n+1, n/10)
            jobs = list(b.pending.values())
            self.assertTrue(any(a.sequence == c.sequence and a.context != c.context for a in jobs for c in jobs))
            for job in jobs:
                b.saved(job.sequence, job.context['directory']+f'/images/{job.sequence:06}.png', job.context)
            for number,target in ((1,first),(2,second)):
                manifest = json.loads((root/f'captures/{number:06}.json').read_text())
                self.assertTrue(manifest['complete'], manifest['reasons'])
                self.assertTrue(all(f['filename'].startswith(target['directory']) for f in manifest['frames']))
                self.assertEqual(manifest['target']['rotation_degrees'], target['rotation_degrees'])
            self.assertEqual(errors, [])
            b.close()


if __name__ == '__main__':
    unittest.main()
