import tempfile
import unittest
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from runtime.stream import MAX_REQUEST, StreamError, read_request


class StreamTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "archive"

    def test_raw_offsets_and_concurrent_reads(self):
        self.path.write_bytes(bytes(range(128)))
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda n: read_request(self.path, n, 1, 1, "raw"), range(128)))
        self.assertEqual(b"".join(results), bytes(range(128)))

    def test_zlib_at_offset_in_archive(self):
        original = b"fixture" * 200
        compressed = zlib.compress(original)
        self.path.write_bytes(b"before" + compressed + b"after")
        self.assertEqual(read_request(self.path, 6, len(compressed), len(original), "zlib"), original)

    def test_truncated_corrupt_and_trailing_streams(self):
        compressed = zlib.compress(b"sample")
        for data in (compressed[:-1], compressed[:-1] + bytes([compressed[-1] ^ 1]),
                     compressed + b"tail", compressed * 2):
            with self.subTest(data=data), self.assertRaises(StreamError):
                self.path.write_bytes(data)
                read_request(self.path, 0, len(data), 6, "zlib")

    def test_oversized_output_is_rejected(self):
        data = zlib.compress(bytes(1024 * 1024))
        self.path.write_bytes(data)
        with self.assertRaisesRegex(StreamError, "Decoded size"):
            read_request(self.path, 0, len(data), 16, "zlib")

    def test_invalid_requests_before_open(self):
        with patch.object(Path, "open", side_effect=AssertionError("unexpected open")):
            for args in ((-1, 8, 8, "raw"), (0, MAX_REQUEST + 1, 8, "zlib"),
                         (0, 8, MAX_REQUEST + 1, "zlib"), (0, 8, 0, "bcpack"),
                         (0, 8, 0, "raw")):
                with self.subTest(args=args), self.assertRaises(StreamError):
                    read_request(self.path, *args)

    def test_missing_and_out_of_range(self):
        with self.assertRaisesRegex(StreamError, "read failed"):
            read_request(self.path, 0, 1, 1, "raw")
        self.path.write_bytes(b"known")
        with self.assertRaisesRegex(StreamError, "exceeds"):
            read_request(self.path, 4, 2, 2, "raw")
