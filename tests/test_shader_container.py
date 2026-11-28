import struct
import unittest

from graphics.fixture_shader import make_container
from graphics.shader_container import ShaderFormatError, extract_native_stages


class ShaderContainerTests(unittest.TestCase):
    def setUp(self):
        self.code = struct.pack("<II", 0xbe800381, 0xbf810000)
        self.container = bytearray(make_container(self.code))

    def test_extracts_code_and_wave_size(self):
        stage, = extract_native_stages(self.container)
        self.assertEqual((stage.code, stage.wave_size), (self.code, 32))

    def test_invalid_part_and_xdat_ranges(self):
        for position, invalid in ((32, 0), (44 + 40, 0xffffffff), (44 + 44, 0xffffffff)):
            with self.subTest(position=position), self.assertRaises(ShaderFormatError):
                data = self.container[:]
                struct.pack_into("<I", data, position, invalid)
                extract_native_stages(data)

    def test_rejects_invalid_compression_or_decoded_size(self):
        for position in (44 + 60 + 24, 44 + 60 + 16):
            with self.subTest(position=position), self.assertRaises(ShaderFormatError):
                data = self.container[:]
                data[position] ^= 1
                extract_native_stages(data)

    def test_only_nested_dxil_may_contain_the_placeholder(self):
        struct.pack_into("<I", self.container, 44 + 48, 0x12)
        with self.assertRaisesRegex(ShaderFormatError, "overlaps the native placeholder"):
            extract_native_stages(self.container)
