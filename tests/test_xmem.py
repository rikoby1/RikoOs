import struct
import unittest

from runtime.pages import PAGE_SIZE, PageMemory
from runtime.xmem import PhysicalCalls


class XmemTests(unittest.TestCase):
    def test_guest_calls_reserve_large_range_without_residency(self):
        count = 100_000
        mapped = bytearray(8 + count * 8)
        base = 0x1000_0000
        pages = PageMemory()
        calls = PhysicalCalls(mapped, base, pages)
        struct.pack_into("<Q", mapped, 0, count)
        self.assertEqual(calls.allocate(0, base, base + 8), 1)
        self.assertEqual(pages.usage(), (count, 0))
        first, = struct.unpack_from("<Q", mapped, 8)
        self.assertEqual(pages.read_page(first), bytes(PAGE_SIZE))
        pages.map_list(7, (first,))
        pages.bind_write(7, PAGE_SIZE - 1, 1)(b"!")
        self.assertEqual(pages.usage(), (count, 1))
        self.assertEqual(calls.free(count, base + 8), 1)
        self.assertEqual(pages.usage(), (0, 0))

    def test_invalid_pointers_and_flags_leave_state_unchanged(self):
        mapped = bytearray(struct.pack("<Q", 2) + bytes(16))
        pages = PageMemory(max_reserved=8, max_resident=1)
        calls = PhysicalCalls(mapped, 0x1000, pages)
        for flags, count_ptr, ids_ptr in ((0, 0x1000, 0x1008 + 1), (1, 0x1000, 0x1008),
                                          (0, 0x1000, 0x1000), (0, 0, 0x1008)):
            self.assertEqual(calls.allocate(flags, count_ptr, ids_ptr), 0)
        self.assertEqual(pages.usage(), (0, 0))
        self.assertEqual(mapped, struct.pack("<Q", 2) + bytes(16))

    def test_budget_failure_does_not_commit_any_page(self):
        pages = PageMemory(max_reserved=3, max_resident=1)
        first, second = pages.allocate(2)
        with self.assertRaises(MemoryError):
            pages.allocate(2)
        pages.map_list(7, (first, second))
        with self.assertRaises(MemoryError):
            pages.bind_write(7, PAGE_SIZE - 1, 2)(b"!?")
        self.assertEqual(pages.usage(), (2, 0))
        self.assertEqual(pages.read_page(first), bytes(PAGE_SIZE))
