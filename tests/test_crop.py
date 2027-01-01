import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from station.crop import (CropError, ask_model, find_images, load_image, main,
                          parse_regions, process_image, recommend)


def response(*boxes):
    return json.dumps({'regions': [dict(label='page', bbox=b, warnings=[]) for b in boxes]})


class CropTests(unittest.TestCase):
    def test_normalized_coordinates_scale_outwards_on_each_axis(self):
        regions = parse_regions(response([100.1, 200.1, 899.9, 799.9]), (4056, 3040))
        self.assertEqual(regions[0]['model_bbox'], [406, 608, 3650, 2432])

    def test_rejects_bad_boxes_instead_of_silently_clipping(self):
        for box in ([0, 0, 4056, 3040], [-1, 0, 1000, 1000], [500, 0, 200, 1000],
                    [0, 0, float('nan'), 1000], [True, 0, 100, 100], [0, 0, 0, 10], [0, 1]):
            with self.subTest(box=box), self.assertRaises(CropError):
                parse_regions(response(box), (1000, 500))

    def test_invalid_json_and_schema(self):
        for content in ('hello', '{}', '[]', '{"regions": [null]}',
                        '{"regions": [{"bbox": [0,0,100,100], "warnings": "x"}]}'):
            with self.subTest(content=content), self.assertRaises(CropError):
                parse_regions(content, (1000, 500))
        self.assertEqual(parse_regions('```json\n{"regions": []}\n```', (100, 100)), [])

    def test_multiple_pages_deduplication_padding_and_order(self):
        with Image.new('RGB', (1000, 500)) as image:
            regions = recommend(image, response([550, 100, 950, 900], [50, 100, 450, 900],
                                                [51, 101, 450, 900]), refine=False, padding=4)
        self.assertEqual([r['bbox'] for r in regions], [[46, 46, 454, 454], [546, 46, 954, 454]])
        self.assertEqual([r['id'] for r in regions], [1, 2])

    def test_frame_boundary_padding_is_clipped_and_flagged(self):
        with Image.new('RGB', (1000, 500)) as image:
            region = recommend(image, response([0, 0, 1000, 1000]), refine=False)[0]
        self.assertEqual(region['bbox'], [0, 0, 1000, 500])
        self.assertTrue(region['warnings'])

    def test_edges_refine_two_pages_without_selecting_backing_mat(self):
        with Image.new('RGB', (1000, 700), '#242424') as image:
            draw = ImageDraw.Draw(image)
            draw.rectangle((10, 10, 990, 690), fill='#776655')
            draw.rectangle((100, 100, 440, 600), fill='white')
            draw.rectangle((560, 100, 900, 600), fill='white')
            # Coarse model estimates; contours should recover the paper edges.
            regions = recommend(image, response([95, 135, 445, 865], [555, 135, 905, 865]), padding=0)
        self.assertEqual(len(regions), 2)
        for region, expected in zip(regions, ([100, 100, 441, 601], [560, 100, 901, 601])):
            self.assertEqual(region['boundary_method'], 'model+edges')
            self.assertTrue(all(abs(a-b) <= 3 for a, b in zip(region['bbox'], expected)))

    def test_missing_contours_preserve_model_box_and_flag_review(self):
        with Image.new('RGB', (1000, 500), 'gray') as image:
            region = recommend(image, response([100, 100, 900, 900]), padding=0)[0]
        self.assertEqual(region['bbox'], region['model_bbox'])
        self.assertEqual(region['boundary_method'], 'model')
        self.assertTrue(region['warnings'])

    def test_exif_orientation_and_multiframe_rejection(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'rotated.jpg'
            with Image.new('RGB', (80, 40), 'white') as image:
                exif = image.getexif()
                exif[274] = 6
                image.save(path, exif=exif)
                image.save(Path(folder)/'multi.tiff', save_all=True, append_images=[image])
            with load_image(path) as oriented:
                self.assertEqual(oriented.size, (40, 80))
            with self.assertRaisesRegex(CropError, 'multi-frame'):
                load_image(Path(folder)/'multi.tiff')

    def test_directory_scan_excludes_generated_outputs_and_previews(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('images/a.PNG', 'previews/a.jpg', 'out/crop.png', 'images/b.jpg'):
                path = root/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            files = find_images([root, root/'images/a.PNG'], root/'out', True)
            self.assertEqual(files, sorted([root/'images/a.PNG', root/'images/b.jpg']))

    def test_full_http_pipeline_writes_multiple_crops_and_preserves_source(self):
        captured = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                captured.append((self.path, body, self.headers.get('Authorization')))
                result = dict(choices=[dict(finish_reason='stop', message=dict(content=
                    response([50, 100, 450, 900], [550, 100, 950, 900])))])
                encoded = json.dumps(result).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                source = root/'source.png'
                with Image.new('RGB', (2000, 1000), 'white') as image:
                    image.save(source)
                before = hashlib.sha256(source.read_bytes()).digest()
                kwargs = dict(base_url=f'http://127.0.0.1:{server.server_port}/v1',
                              model='test-model', target='pages', api_key='test-key',
                              max_side=800, refine=False, save_crops=True)
                result_path = process_image(source, root/'out', **kwargs)
                result = json.loads(result_path.read_text())
                self.assertEqual(result['model_input_size'], [800, 400])
                self.assertEqual(result['image_size'], [2000, 1000])
                self.assertEqual(result['regions'][0]['bbox'], [96, 96, 904, 904])
                with Image.open(result_path.parent/'crop-001.png') as crop:
                    self.assertEqual(crop.size, (808, 808))
                self.assertTrue((result_path.parent/'overlay.png').is_file())
                self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), before)
                self.assertNotEqual(process_image(source, root/'out', **kwargs), result_path)
            path, body, auth = captured[0]
            self.assertEqual(path, '/v1/chat/completions')
            self.assertEqual(auth, 'Bearer test-key')
            data_url = body['messages'][0]['content'][0]['image_url']['url']
            with Image.open(io.BytesIO(base64.b64decode(data_url.split(',')[1]))) as sent:
                self.assertEqual(sent.size, (800, 400))
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=3)

    def test_truncated_api_output_is_rejected(self):
        payload = dict(choices=[dict(finish_reason='length', message=dict(content=response()))])
        with Image.new('RGB', (100, 100)) as image, patch('station.crop.urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps(payload).encode()
            with self.assertRaisesRegex(CropError, 'truncated'):
                ask_model(image, base_url='http://localhost:8000/v1', model='test', target='pages')

    def test_transient_server_error_retries(self):
        from urllib.error import HTTPError
        with Image.new('RGB', (100, 100)) as image, patch('station.crop.urlopen') as request, \
                patch('station.crop.time.sleep'):
            good = request.return_value
            good.__enter__.return_value.read.return_value = json.dumps(dict(
                choices=[dict(message=dict(content=response()), finish_reason='stop')])).encode()
            request.side_effect = [HTTPError('http://localhost', 503, 'busy', {}, None), good]
            content, _ = ask_model(image, base_url='http://localhost/v1', model='test', target='pages')
            self.assertEqual(parse_regions(content, image.size), [])
            self.assertEqual(request.call_count, 2)

    def test_no_objects_is_explicit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with Image.new('RGB', (100, 100), 'white') as image:
                image.save(root/'empty.png')
            with patch('station.crop.ask_model', return_value=(response(), [100, 100])):
                path = process_image(root/'empty.png', root/'out', base_url='unused', model='test', target='pages')
            result = json.loads(path.read_text())
            self.assertEqual(result['status'], 'no_objects')
            self.assertEqual(result['regions'], [])

    def test_batch_continues_after_invalid_image_and_records_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'bad.png').write_bytes(b'not an image')
            with Image.new('RGB', (100, 100)) as image:
                image.save(root/'good.png')
            with patch('station.crop.ask_model', return_value=(response(), [100, 100])):
                code = main([str(root), '--output', str(root/'out')])
            entries = [json.loads(line) for line in next((root/'out').glob('run-*.jsonl')).read_text().splitlines()]
            self.assertEqual(code, 1)
            self.assertEqual([e['status'] for e in entries], ['error', 'ok'])


if __name__ == '__main__':
    unittest.main()
