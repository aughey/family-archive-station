import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'prepare-capture.py'
spec = importlib.util.spec_from_file_location('prepare_capture', SCRIPT)
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


def chunk(kind, payload):
    return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload) & 0xffffffff)


def image():
    raw = b''.join(b'\x00' + bytes([row % 256, 20, 30]) * 300 for row in range(200))
    data = zlib.compress(raw, 1)
    return (prepare.SIGNATURE + chunk(b'IHDR', struct.pack('>IIBBBBB', 300, 200, 8, 2, 0, 0, 0))
            + chunk(b'tEXt', b'Comment\x00preserve this metadata') + chunk(b'IDAT', data[:20])
            + chunk(b'IDAT', data[20:]) + chunk(b'IEND', b''))


class PreparationTests(unittest.TestCase):
    def test_lossless_and_exact_non_png_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, stage = root / 'original', root / 'stage'
            (source / 'empty').mkdir(parents=True)
            original = image()
            (source / 'photo.png').write_bytes(original)
            (source / '.hidden').write_bytes(b'original metadata\x00\xff')
            command = [sys.executable, str(SCRIPT), '--source', str(source), '--stage', str(stage), '--workers', '2']
            subprocess.run(command, check=True, capture_output=True)
            optimized = (stage / 'photo.png').read_bytes()
            self.assertLess(len(optimized), len(original))
            self.assertEqual(prepare.png_parts(original), prepare.png_parts(optimized))
            self.assertEqual((source / 'photo.png').read_bytes(), original)
            self.assertEqual((stage / '.hidden').read_bytes(), (source / '.hidden').read_bytes())
            self.assertTrue((stage / 'empty').is_dir())
            # A retry repairs a damaged staged file and preserves verified originals.
            (stage / 'photo.png').write_bytes(b'broken staging file')
            result = subprocess.run(command + ['--verify-source'], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            subprocess.run(command, check=True, capture_output=True)
            self.assertEqual((stage / 'photo.png').read_bytes(), optimized)
            manifest = json.loads((stage / prepare.PROVENANCE).read_text())
            self.assertEqual(manifest['files']['photo.png']['source_sha256'], prepare.digest(original))
            self.assertNotIn('source_root', manifest)
            (source / '.hidden').write_bytes(b'changed')
            result = subprocess.run(command + ['--verify-source'], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            result = subprocess.run(command, capture_output=True)
            self.assertNotEqual(result.returncode, 0)

    def test_corruption_refused(self):
        corrupted = bytearray(image())
        corrupted[40] ^= 1
        with self.assertRaises(ValueError):
            prepare.png_parts(bytes(corrupted))
        with self.assertRaises(ValueError):
            prepare.png_parts(image()[:-5])

    def test_keeps_original_when_compression_does_not_shrink(self):
        original = (prepare.SIGNATURE + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
                    + chunk(b'IDAT', zlib.compress(b'\x00\x10\x20\x30', 9)) + chunk(b'IEND', b''))
        with tempfile.TemporaryDirectory() as folder:
            source, stage = Path(folder) / 'source', Path(folder) / 'stage'
            source.mkdir()
            stage.mkdir()
            (source / 'tiny.png').write_bytes(original)
            prepare.prepare_one(source, stage, 'tiny.png', None, 6)
            self.assertEqual((stage / 'tiny.png').read_bytes(), original)

    def test_stage_inside_source_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, str(SCRIPT), '--source', folder,
                                     '--stage', str(Path(folder) / 'stage')], capture_output=True)
            self.assertNotEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
