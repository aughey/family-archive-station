import io
import unittest
from types import SimpleNamespace

from station.keyboard import DEFAULT_CODES, DEFAULT_LABELS, Events, validate


class KeyboardTests(unittest.TestCase):
    def recorder(self):
        output = io.BytesIO()
        status = SimpleNamespace(data=dict(bytes_finalized=0, labels=DEFAULT_LABELS))
        return Events(output, status, DEFAULT_CODES, [False]*11, False), output, status.data

    def test_all_keypad_keys_and_repeat(self):
        recorder, output, status = self.recorder()
        for code in DEFAULT_CODES:
            for value in (1, 2, 1, 0, 0):
                recorder.accept(1, code, value, "2026-12-29T00:00:00Z")
        self.assertEqual(status['press_counts'], [1]*11)
        self.assertEqual(status['release_counts'], [1]*11)
        self.assertEqual(status['event_count'], 22)
        self.assertEqual(len(output.getvalue().splitlines()), 22)
        self.assertIn(b'"label": "Enter"', output.getvalue())

    def test_other_keys_and_overflow(self):
        recorder, output, _ = self.recorder()
        recorder.accept(1, 2, 1, "unused")  # top-row 1 is not keypad 1
        recorder.accept(1, 69, 1, "unused")  # Num Lock is not a button
        self.assertEqual(output.getvalue(), b'')
        with self.assertRaisesRegex(RuntimeError, 'gap'):
            recorder.accept(0, 3, 0, "unused")

    def test_mapping_validation(self):
        validate({})
        for config in ({'key_codes': [79,79]}, {'key_codes': [True]}, {'labels': ['1']}):
            with self.assertRaises(ValueError):
                validate(config)


if __name__ == '__main__':
    unittest.main()
