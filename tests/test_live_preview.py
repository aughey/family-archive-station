import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from station.common import write_json


class LivePreviewTests(unittest.TestCase):
    def test_preview_only_keeps_full_resolution_main_stream(self):
        from types import SimpleNamespace
        from station.camera import PiCamera
        calls = []
        class FakeCamera:
            def __init__(self, index):
                pass
            def create_still_configuration(self, **kwargs):
                calls.append(kwargs)
                return kwargs
            def configure(self, setup):
                pass
            def set_controls(self, controls):
                pass
            def start(self):
                pass
        config = dict(index=0, width=4056, height=3040, preview_only=True, fps=.75, controls={})
        monitor = dict(live_preview=True, preview_width=960, preview_fps=8)
        with patch.dict('sys.modules', {'picamera2': SimpleNamespace(Picamera2=FakeCamera)}):
            PiCamera(config, monitor)
        self.assertEqual(calls[0]['main']['size'], (4056, 3040))
        self.assertEqual(calls[0]['lores']['size'], (960, 720))

    def test_picamera_preview_does_not_copy_main_stream_and_preserves_full_range(self):
        import numpy as np
        from types import SimpleNamespace
        from station.camera import PiCamera
        calls = []
        class Request:
            def get_metadata(self):
                return {}
            def make_array(self, name):
                calls.append(name)
                return np.full((360, 320), 128, dtype=np.uint8)
            def release(self):
                calls.append('released')
        class Mapped:
            def __init__(self, request, name):
                self.array = np.full((240, 320, 3), 128, dtype=np.uint8)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
        source = PiCamera.__new__(PiCamera)
        source.camera = SimpleNamespace(capture_request=lambda: Request())
        source.config = dict(width=320, height=240, preview_only=True)
        source.preview_size = (320, 240)
        with patch.dict('sys.modules', {'picamera2': SimpleNamespace(MappedArray=Mapped)}):
            original, preview, _, _, focus = source.capture_live(False)
        self.assertIsNone(original)
        self.assertEqual(calls, ['lores', 'released'])
        self.assertEqual(preview.getpixel((0, 0)), (128, 128, 128))
        self.assertEqual(focus['roi'], dict(x=0, y=0, width=320, height=240))
        preview.close()

    def setup_session(self, root, ram, preview_only=False):
        from station.session import REPO
        c = json.loads((REPO/'config.example.json').read_text())
        c['documents']['enabled'] = False
        c['integrated_audio'] = False
        c['keyboard']['enabled'] = False
        c['camera'].update(capture_mode='continuous', width=320, height=240, fps=1, format='png', png_encoder='pillow',
                           writer_workers=1, queue_frames=2, preview_only=preview_only)
        c['monitor'].update(live_preview=True, live_preview_directory=str(ram), preview_fps=8, preview_width=320)
        for sub in ('images', 'monitor/status'):
            (root/sub).mkdir(parents=True)
        write_json(root/'session.json', {'session_id': 'live-preview-test'})
        write_json(root/'config.json', c)
        return c

    def test_preview_only_never_encodes_or_saves_archives(self):
        from station import camera
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as ram:
            root = Path(folder)
            self.setup_session(root, Path(ram), preview_only=True)
            with patch('station.camera.publish_image', side_effect=AssertionError('archive encoder called')):
                camera.run(root, simulate=True, max_frames=8)
            status = json.loads((root/'monitor/status/camera.json').read_text())
            self.assertEqual(status['frames_finalized'], 0)
            self.assertEqual(status['frames_acquired'], 0)
            self.assertGreaterEqual(status['preview_frames'], 5)
            self.assertEqual(status['error_count'], 0)
            self.assertEqual(list((root/'images').iterdir()), [])
            self.assertFalse((root/'monitor/latest.jpg').exists())
            self.assertTrue((Path(ram)/'latest.jpg').read_bytes().startswith(b'\xff\xd8'))

    def test_preview_advances_while_archive_writer_is_blocked(self):
        from station import camera
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as ram:
            root, ram = Path(folder), Path(ram)
            self.setup_session(root, ram)
            publish = camera.publish_image
            observations = []
            def slow_writer(*args, **kwargs):
                time.sleep(.2)
                before = (ram/'latest.jpg').stat().st_mtime_ns
                time.sleep(.5)
                observations.append((ram/'latest.jpg').stat().st_mtime_ns > before)
                publish(*args, **kwargs)
            with patch('station.camera.publish_image', side_effect=slow_writer):
                camera.run(root, simulate=True, duration=1.4)
            status = json.loads((root/'monitor/status/camera.json').read_text())
            # The first write overlaps acquisition; a final write may drain
            # after acquisition has stopped, when previews correctly stop too.
            self.assertTrue(observations[0])
            self.assertGreater(status['preview_frames'], status['frames_finalized'])
            self.assertGreater(status['frames_finalized'], 0)
            self.assertEqual(status['error_count'], 0)
            self.assertTrue((root/'monitor/latest.jpg').exists())

    def test_stream_uses_newest_ram_frame_and_keeps_static_server_responsive(self):
        from functools import partial
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.request
        from station.monitor import Handler
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            preview = root/'latest.jpg'
            preview.write_bytes(b'first-jpeg')
            (root/'index.html').write_text('dashboard')
            server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=str(root), preview_path=preview))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            def read_frame(response):
                self.assertEqual(response.readline(), b'--frame\r\n')
                self.assertEqual(response.readline(), b'Content-Type: image/jpeg\r\n')
                size = int(response.readline().split(b':')[1])
                self.assertEqual(response.readline(), b'\r\n')
                data = response.read(size)
                self.assertEqual(response.read(2), b'\r\n')
                return data
            try:
                with urllib.request.urlopen(base+'/live.mjpg', timeout=3) as response:
                    self.assertEqual(read_frame(response), b'first-jpeg')
                    replacement = root/'replacement.jpg'
                    replacement.write_bytes(b'newest-jpeg')
                    replacement.replace(preview)
                    self.assertEqual(read_frame(response), b'newest-jpeg')
                    with urllib.request.urlopen(base+'/', timeout=3) as page:
                        self.assertEqual(page.read(), b'dashboard')
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == '__main__':
    unittest.main()
