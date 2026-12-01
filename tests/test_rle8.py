import unittest

from graphics.rle8 import decode


class BitmapRuns(unittest.TestCase):
    def test_bottom_up_runs_literals_padding_and_delta(self):
        data = bytes.fromhex("02 05 00 03 01 02 03 00 00 00 00 02 02 00 03 09 00 01")
        self.assertEqual(decode(data, 5, 2), b"\0\0\x09\x09\x09\x05\x05\x01\x02\x03")

    def test_rejects_out_of_frame_runs_and_malformed_escapes(self):
        for packet in ("06 05 00 01", "00 02 05 00 00 01", "00 02 02",
                       "00 03 01 02 03", "00 03 01 02 03 04 00 01",
                       "01 02", "00 01 00 01"):
            with self.subTest(packet=packet), self.assertRaises(ValueError):
                decode(bytes.fromhex(packet), 5, 2)
