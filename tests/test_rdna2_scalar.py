import struct
import unittest

from graphics.rdna2_scalar import UnsupportedInstruction, lower


def encode(*words):
    return struct.pack("<" + "I" * len(words), *words)


class ScalarTests(unittest.TestCase):
    def test_shared_literal_and_carry(self):
        shader = lower(encode(0x8000ffff, 0xffffffff, 0xbe8103fd, 0xbf810000))
        self.assertEqual(shader, ["uint sum0 = 0xffffffffu + 0xffffffffu;",
                                  "uint scc = uint(sum0 < 0xffffffffu);",
                                  "uint s0 = sum0;", "uint s1 = scc;"])

    def test_rejects_uninitialized_register_and_truncated_literal(self):
        for words in ((0xbe800301, 0xbf810000), (0xbe8003ff,), (0x80000000, 0xbf810000)):
            with self.subTest(words=words), self.assertRaises(UnsupportedInstruction):
                lower(encode(*words))

    def test_rejects_unknown_opcode_or_instructions_after_end(self):
        for words in ((0xdeadbeef, 0xbf810000), (0xbe800380, 0xbf810000, 0xbe800380)):
            with self.subTest(words=words), self.assertRaises(UnsupportedInstruction):
                lower(encode(*words))

    def test_vop3_nop_consumes_its_literal(self):
        shader = lower(encode(0xd5800000, 255 << 18, 0xbf810000, 0xbe800381, 0xbf810000))
        self.assertEqual(shader, ["uint s0 = 1u;"])
        with self.assertRaisesRegex(UnsupportedInstruction, "NOP literal"):
            lower(encode(0xd5800000, 255 << 18))
