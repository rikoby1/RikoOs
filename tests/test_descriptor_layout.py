import struct
import unittest

from graphics.descriptor_layout import APPEND, read_descriptor_tables
from graphics.shader_container import ShaderFormatError


def fixture(version=2, second=APPEND, second_kind=2):
    size = 20 if version == 1 else 24
    payload = bytearray(68 + size * 3)
    struct.pack_into("<6I", payload, 0, version, 2, 24, 0, 0, 0)
    struct.pack_into("<6I", payload, 24, 0, 5, 48, 0, 0, 56)
    struct.pack_into("<4I", payload, 48, 2, 64, 1, 64 + 2 * size)
    for i, (kind, count, register, space, offset) in enumerate(
        ((0, 2, 3, 4, 2), (second_kind, 1, 0, 0, second), (3, 1, 7, 2, 0))
    ):
        fields = (kind, count, register, space)
        if version == 2:
            fields += (0,)
        struct.pack_into("<" + "I" * (len(fields) + 1), payload, 64 + i * size, *fields, offset)
    return struct.pack("<4s16xHHIII4sI", b"DXBC", 1, 0, 44 + len(payload), 1, 36,
                       b"RTS0", len(payload)) + payload


class DescriptorLayoutTests(unittest.TestCase):
    def test_register_spaces_and_appended_offsets(self):
        for version in (1, 2):
            with self.subTest(version=version):
                resources, samplers = read_descriptor_tables(fixture(version)).tables
                self.assertEqual(resources.resolve("srv", 4, 4), 3)
                self.assertEqual(resources.resolve("cbv", 0, 0), 4)
                self.assertEqual(samplers.resolve("sampler", 2, 7), 0)
                with self.assertRaises(KeyError):
                    resources.resolve("srv", 0, 4)

    def test_overlapping_slots_and_mixed_sampler_table_rejected(self):
        with self.assertRaises(ShaderFormatError):
            read_descriptor_tables(fixture(second=2))
        with self.assertRaisesRegex(ShaderFormatError, "separate tables"):
            read_descriptor_tables(fixture(second_kind=3))
