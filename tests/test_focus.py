import unittest

import numpy as np
from PIL import Image, ImageFilter

from station.focus import measure_focus


class Focus(unittest.TestCase):
    def test_second_derivative_is_signed_and_not_clipped(self):
        pixels = ((np.indices((32, 32)).sum(axis=0) % 2) * 255).astype(np.uint8)
        with Image.fromarray(pixels).convert('RGB') as image:
            self.assertAlmostEqual(measure_focus(image)['score'], 1020**2)

    def test_defocus_reduces_score_without_changing_original(self):
        pixels = (((np.indices((768, 768)) // 16).sum(axis=0) % 2) * 255).astype(np.uint8)
        with Image.fromarray(pixels).convert('RGB') as image:
            original = image.tobytes()
            sharp = measure_focus(image)
            scores = [sharp['score']]
            for radius in (1, 2, 4):
                with image.filter(ImageFilter.GaussianBlur(radius)) as blurred:
                    scores.append(measure_focus(blurred)['score'])
            self.assertTrue(all(a > b for a, b in zip(scores, scores[1:])), scores)
            self.assertEqual(sharp['roi'], dict(x=128, y=128, width=512, height=512))
            self.assertEqual(image.tobytes(), original)

    def test_flat_and_outside_crop_do_not_create_focus(self):
        with Image.new('RGB', (768, 768), 'white') as image:
            image.paste('black', (0, 0, 100, 768))
            self.assertEqual(measure_focus(image)['score'], 0)
        with Image.new('RGB', (2, 2)) as image:
            self.assertIsNone(measure_focus(image))
