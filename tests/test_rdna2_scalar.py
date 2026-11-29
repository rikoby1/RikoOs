import struct
import unittest

from graphics.rdna2_scalar import UnsupportedInstruction, lower


def encode(*words):
    return struct.pack("<" + "I" * len(words), *words)


class ScalarTests(unittest.TestCase):
    def test_signed_add_sub_uses_wrapping_result_and_signed_overflow(self):
        for opcode, operator, other_delta in (
            (0x81000000, "+", "1u ^ signed_result0"), (0x81800000, "-", "0x7fffffffu ^ 1u"),
        ):
            with self.subTest(opcode=opcode):
                shader = lower(encode(opcode | 0x81ff, 0x7fffffff, 0xbf810000))
                self.assertEqual(shader, [
                    f"uint signed_result0 = 0x7fffffffu {operator} 1u;",
                    f"uint scc = uint((((0x7fffffffu ^ signed_result0) & ({other_delta})) & 0x80000000u) != 0u);",
                    "uint s0 = signed_result0;",
                ])

    def test_signed_multiply_keeps_low_word_and_preserves_scc(self):
        shader = lower(encode(0xbf008080, 0x9300ffff, 0xffffffff, 0xbe8103fd, 0xbf810000))
        self.assertEqual(shader, [
            "uint scc = uint(0u == 0u);", "uint s0 = 0xffffffffu * 0xffffffffu;", "uint s1 = scc;",
        ])
        with self.assertRaisesRegex(UnsupportedInstruction, "Uninitialized SCC"):
            lower(encode(0x93008281, 0x85008182, 0xbf810000))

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

    def test_flat_scratch_readback_and_vector_lowering(self):
        isa = encode(0xba80f814, 1, 0xb901f814, 0x7e020201, 0x34000281, 0x36000083, 0xbf810000)
        self.assertEqual(lower(isa, output="v0"), [
            "uint flat_scratch_low = 0x00000001u;", "uint s1 = flat_scratch_low;",
            "uint v1 = s1;", "uint v0 = (v1 << (1u & 31u));", "v0 = (v0 & 3u);",
        ])

    def test_signed_immediate_and_uninitialized_scratch_rejection(self):
        self.assertEqual(lower(encode(0xb000ffff, 0xbf810000)), ["uint s0 = 0xffffffffu;"])
        with self.assertRaises(UnsupportedInstruction):
            lower(encode(0xb900f814, 0xbf810000))
        with self.assertRaisesRegex(UnsupportedInstruction, "Uninitialized vector"):
            lower(encode(0x34000281, 0xbf810000), output="v0")

    def test_scalar_bitfield_clamps_to_register_width_and_updates_scc(self):
        program = encode(0x9400ff02, 0x007f001f, 0xbf810000)
        self.assertEqual(lower(program, input_sgprs=(2,)), [
            "uint s2 = rdna_input.sgpr[0];", "int lo0 = int(0x007f001fu & 31u);",
            "int width0 = min(int((0x007f001fu >> 16u) & 127u), 32 - lo0);",
            "uint field0 = uint(bitfieldExtract(int(s2), lo0, width0));",
            "uint scc = uint(field0 != 0u);", "uint s0 = field0;",
        ])
        with self.assertRaises(UnsupportedInstruction):
            lower(program)
        with self.assertRaisesRegex(ValueError, "Invalid guest SGPR"):
            lower(program, input_sgprs=(2, 2))


    def test_subtract_borrow_and_select_preserves_scc(self):
        shader = lower(encode(0x80808281, 0x85008182, 0xbe8103fd, 0xbf810000))
        self.assertEqual(shader, [
            "uint diff0 = 1u - 2u;", "uint scc = uint(1u < 2u);",
            "uint s0 = diff0;", "s0 = scc != 0u ? 2u : 1u;", "uint s1 = scc;",
        ])
        with self.assertRaisesRegex(UnsupportedInstruction, "Uninitialized SCC"):
            lower(encode(0x85008182, 0xbf810000))

    def test_minmax_sets_scc_from_strict_signed_or_unsigned_comparison(self):
        for opcode, comparison in (
            (0x83000000, "int(0xffffffffu) < int(2u)"),
            (0x83800000, "0xffffffffu < 2u"),
            (0x84000000, "int(0xffffffffu) > int(2u)"),
            (0x84800000, "0xffffffffu > 2u"),
        ):
            with self.subTest(opcode=opcode):
                self.assertEqual(lower(encode(opcode | 0x82c1, 0xbe8103fd, 0xbf810000)), [
                    f"uint choice0 = ({comparison}) ? 0xffffffffu : 2u;",
                    f"uint scc = uint({comparison});", "uint s0 = choice0;", "uint s1 = scc;",
                ])

    def test_32_bit_bitwise_operators_and_shift_counts(self):
        for opcode, expression in (
            (0x87000000, "s2 & 33u"), (0x88000000, "s2 | 33u"),
            (0x89000000, "s2 ^ 33u"), (0x8f000000, "s2 << (33u & 31u)"),
            (0x90000000, "s2 >> (33u & 31u)"), (0x91000000, "uint(int(s2) >> (33u & 31u))"),
        ):
            with self.subTest(opcode=opcode):
                shader = lower(encode(opcode | 0xa102, 0xbf810000), input_sgprs=(2,))
                self.assertEqual(shader[1:3], [f"uint bits0 = {expression};", "uint scc = uint(bits0 != 0u);"])


    def test_scc_compare_and_nested_forward_branches(self):
        shader = lower(encode(0xbe800381, 0xbf0480c1, 0xbf840003, 0xbf088002,
                              0xbf850001, 0xbe800380, 0xbf810000), input_sgprs=(2,))
        self.assertEqual(shader, [
            "uint s2 = rdna_input.sgpr[0];",
            "uint s0 = 1u;", "uint scc = uint(int(0xffffffffu) < int(0u));",
            "if (scc != 0u) {", "scc = uint(s2 > 0u);",
            "if (scc == 0u) {", "s0 = 0u;", "}", "}",
        ])

    def test_branch_must_land_on_an_instruction_and_keep_output_initialized(self):
        for words, reason in (
            ((0xbf850001, 0xbe800380, 0xbf810000), "Uninitialized SCC"),
            ((0xbf008080, 0xbf84ffff, 0xbf810000), "Unsupported SCC branch target"),
            ((0xbf008080, 0xbf840004, 0xbe800381, 0xbf810000), "Unsupported SCC branch target"),
            ((0xbf008080, 0xbf840001, 0xbe8003ff, 0x12345678, 0xbf810000), "instruction operand"),
            ((0xbf008080, 0xbf840001, 0xbe800380, 0xbf810000), "Expected s0"),
            ((0xbf008080, 0xbf840001, 0xbf850001, 0xbe800381, 0xbf810000), "Unsupported SCC branch target"),
        ):
            with self.subTest(words=words), self.assertRaisesRegex(UnsupportedInstruction, reason):
                lower(encode(*words))


    def test_carry_chains_use_previous_scc_and_detect_overflow_without_wide_types(self):
        shader = lower(encode(0x800081c1, 0x8200c180, 0x82808080, 0xbf810000))
        self.assertEqual(shader, [
            "uint sum0 = 0xffffffffu + 1u;", "uint scc = uint(sum0 < 0xffffffffu);", "uint s0 = sum0;",
            "uint base1 = 0u + 0xffffffffu;", "uint with_carry1 = base1 + scc;",
            "scc = uint(base1 < 0u || with_carry1 < base1);", "s0 = with_carry1;",
            "uint base2 = 0u - 0u;", "uint with_carry2 = base2 - scc;",
            "scc = uint(0u < 0u || base2 < scc);", "s0 = with_carry2;",
        ])
        for word in (0x82008181, 0x82808181):
            with self.assertRaisesRegex(UnsupportedInstruction, "Uninitialized SCC"):
                lower(encode(word, 0xbf810000))


    def test_scalar_bitfield_mask_leaves_scc_and_bit_tests_mask_indices(self):
        shader = lower(encode(0xbf0c8102, 0x9200a182, 0xbe8103fd,
                              0xbf0da102, 0xbf810000), input_sgprs=(2,))
        self.assertEqual(shader, [
            "uint s2 = rdna_input.sgpr[0];",
            "uint scc = uint(((s2 >> (1u & 31u)) & 1u) == 0u);",
            "uint s0 = ((1u << (2u & 31u)) - 1u) << (33u & 31u);",
            "uint s1 = scc;", "scc = uint(((s2 >> (33u & 31u)) & 1u) == 1u);",
        ])
        with self.assertRaisesRegex(UnsupportedInstruction, "uninitialized scalar source"):
            lower(encode(0x92008080, 0xbe8103fd, 0xbf810000))
