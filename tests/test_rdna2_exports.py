from dataclasses import replace
import struct
import unittest

from graphics.fixture_shader import make_container
from graphics.rdna2_exports import candidate_exports, decode_export, position_expression
from graphics.rdna2_scalar import UnsupportedInstruction
from graphics.shader_container import extract_native_stages


class ExportTests(unittest.TestCase):
    def test_decodes_position_and_rejects_unsupported_body_or_modifier(self):
        code = struct.pack("<III", 0xf80008cf, 0x03020100, 0xbf810000)
        stage, = extract_native_stages(make_container(code, kind=1, wave_size=64))
        inputs = {i: f"v{i}" for i in range(4)}
        self.assertEqual(position_expression(stage, inputs), "uintBitsToFloat(uvec4(v0, v1, v2, v3))")
        items = candidate_exports(code + b"unparsed")
        self.assertEqual(items, (decode_export(0xf80008cf, 0x03020100),))
        with self.assertRaises(UnsupportedInstruction):
            position_expression(replace(stage, shader_kind=5), inputs)
        with self.assertRaises(UnsupportedInstruction):
            position_expression(replace(stage, code=struct.pack("<I", 0xf8000ccf) + code[4:]), inputs)
        with self.assertRaises(UnsupportedInstruction):
            position_expression(stage, {0: "v0"})
