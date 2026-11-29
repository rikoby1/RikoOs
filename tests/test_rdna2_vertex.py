from dataclasses import replace
import struct
import unittest

from graphics.fixture_shader import make_container
from graphics.rdna2_scalar import UnsupportedInstruction
from graphics.rdna2_vertex import lower_vertex
from graphics.shader_container import extract_native_stages


class VertexLoweringTests(unittest.TestCase):
    def test_explicit_vertex_input_and_complete_export_boundary(self):
        # Original fixture: copy constant 1 to v1 and export v0 and v1.
        words = (0x7e0202f2, 0xf80008cf, 0x01010100, 0xf800020f, 0x01010000, 0xbf810000)
        code = struct.pack("<6I", *words)
        stage, = extract_native_stages(make_container(code, kind=1, wave_size=64))
        source = lower_vertex(stage)
        self.assertIn("uint v0 = uint(gl_VertexIndex);", source)
        self.assertIn("uint v1 = floatBitsToUint(1.0);", source)
        self.assertIn("gl_Position = uintBitsToFloat(uvec4(v0, v1, v1, v1));", source)
        self.assertIn("parameter0 = uintBitsToFloat(uvec4(v0, v0, v1, v1));", source)
        self.assertEqual(lower_vertex(replace(stage, code=code + b"data")), source)
        for malformed in (code[4:], code[:-4], struct.pack("<I", 0xbf820000) + code):
            with self.subTest(code=malformed), self.assertRaises(UnsupportedInstruction):
                lower_vertex(replace(stage, code=malformed))
