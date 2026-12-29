import unittest

from PIL import Image

from station.camera import rotate_capture


class CaptureRotationTests(unittest.TestCase):
    def test_clockwise_direction_with_asymmetric_pixels(self):
        with Image.new('L', (2, 3)) as image:
            image.putdata([1, 2, 3, 4, 5, 6])
            self.assertIs(rotate_capture(image, 0), image)
            for angle, size, pixels in (
                (90, (3, 2), [5, 3, 1, 6, 4, 2]),
                (180, (2, 3), [6, 5, 4, 3, 2, 1]),
                (270, (3, 2), [2, 4, 6, 1, 3, 5]),
            ):
                with self.subTest(angle=angle), rotate_capture(image, angle) as rotated:
                    self.assertEqual(rotated.size, size)
                    self.assertEqual(list(rotated.getdata()), pixels)
            self.assertEqual(list(image.getdata()), [1, 2, 3, 4, 5, 6])
