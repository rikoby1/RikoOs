import struct
import unittest
import zlib

from graphics.fixture_shader import make_container
from graphics.shader_pack import shader_records


def record(name, payload, repeat=None, trailer=b""):
    compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    compressed = compressor.compress(payload) + compressor.flush() + trailer
    size = len(compressed)
    return (bytes([len(name) + 1]) + name + b"\0\x32"
            + struct.pack("<IIII", size, 0, size if repeat is None else repeat, len(payload))
            + compressed)


class ShaderPackTests(unittest.TestCase):
    def test_skips_bad_record_and_respects_limit(self):
        header = b"9FPR" + bytes(60)
        payload = make_container(struct.pack("<II", 0xbe800380, 0xbf810000))
        source = header + record(b"ignored", payload, repeat=1) + record(b"valid", payload)
        self.assertEqual(list(shader_records(source + record(b"second", payload), 1)), [payload])

    def test_skips_incomplete_payload(self):
        prefix = b"9FPR" + bytes(60) + record(b"partial", b"DXBC" + bytes(60))
        self.assertEqual(list(shader_records(prefix[:-2], 16)), [])

    def test_accepts_known_opaque_trailer_size_only(self):
        payload = make_container(struct.pack("<II", 0xbe800380, 0xbf810000))
        header = b"9FPR" + bytes(60)
        self.assertEqual(list(shader_records(header + record(b"valid", payload, trailer=bytes(12)), 1)), [payload])
        self.assertEqual(list(shader_records(header + record(b"invalid", payload, trailer=bytes(11)), 1)), [])
