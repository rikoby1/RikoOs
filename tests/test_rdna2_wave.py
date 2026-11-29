from dataclasses import replace
from struct import pack
import unittest

from graphics.fixture_shader import make_container
from graphics.rdna2_scalar import UnsupportedInstruction
from graphics.rdna2_wave import COMPUTE_SHADER, ENDPGM, READLANE, ReadLane, decode_readlane, lower_indirect_gate
from graphics.shader_container import extract_native_stages


class WaveDecodeTests(unittest.TestCase):
    def test_indirect_gate_decodes_two_reads_in_order_and_rejects_aliasing(self):
        words = (READLANE | 4, 256 | (175 << 9), READLANE | 5, 257 | (143 << 9), ENDPGM)
        stage, = extract_native_stages(make_container(pack("<5I", *words), kind=COMPUTE_SHADER, wave_size=64))
        source = lower_indirect_gate(stage)
        self.assertLess(source.index("wave64_readlane(v0, 47u)"), source.index("wave64_readlane(v1, 15u)"))
        self.assertIn("commands.draws[draw].x *= (s4 & s5);", source)
        for invalid in (
            (words[0], words[1], words[0], words[3], ENDPGM),
            (words[0], words[1], words[2], 258 | (143 << 9), ENDPGM),
            (*words[:-1], 0),
        ):
            with self.subTest(words=invalid), self.assertRaises(UnsupportedInstruction):
                lower_indirect_gate(replace(stage, code=pack("<5I", *invalid)))

    def test_upper_lane_roundtrip_and_eligibility(self):
        code = pack("<3I", READLANE | 4, 256 | (175 << 9), ENDPGM)
        stage, = extract_native_stages(make_container(code, kind=COMPUTE_SHADER, wave_size=64))
        options = {"local_size": (64, 1, 1), "available_vgprs": {0}}
        self.assertEqual(decode_readlane(stage, **options), ReadLane(4, 0, 47))
        for unsupported in (
            replace(stage, shader_kind=13),
            replace(stage, wave_size=32),
            replace(stage, code=pack("<3I", READLANE | 4, 256 | (12 << 9), ENDPGM)),
            replace(stage, code=pack("<3I", READLANE | 4, 257 | (175 << 9), ENDPGM)),
            replace(stage, code=pack("<3I", READLANE | 4, 256 | (175 << 9) | (1 << 30), ENDPGM)),
        ):
            with self.subTest(stage=unsupported), self.assertRaises(UnsupportedInstruction):
                decode_readlane(unsupported, **options)
        with self.assertRaises(UnsupportedInstruction):
            decode_readlane(stage, local_size=(32, 2, 1), available_vgprs={0})
