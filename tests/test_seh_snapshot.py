from dataclasses import replace
from struct import pack
import unittest

from runtime.amd64_unwind import Caller, FrameSite, walk_guest_stack
from runtime.seh_snapshot import ACCESS_VIOLATION, linux_fault, search_fault, unwind_to


class SnapshotFaultTests(unittest.TestCase):
    def test_page_fault_parameters_and_unhandled_linux_faults(self):
        for bits, access in ((0, 0), (2, 1), (16, 8)):
            record = linux_fault(11, 2, 0x2000, address=0x1234, trap=14, page_error=bits)
            self.assertEqual((record.code, record.address, record.arguments),
                             (ACCESS_VIOLATION, 0x2000, (access, 0x1234)))
        self.assertEqual(linux_fault(8, 1, 0x2000).code, 0xc0000094)
        self.assertEqual(linux_fault(4, 2, 0x2000).code, 0xc000001d)
        for signo, code, trap in ((11, 0, 14), (11, 1, 13), (7, 1, 0)):
            with self.assertRaises(ValueError):
                linux_fault(signo, code, 0x2000, trap=trap)

    def test_search_and_unwind_use_distinct_handler_flags(self):
        image = bytearray(b"\x90" * 0x100)
        image[0x60:0x68] = bytes((0x19, 0, 0, 0)) + pack("<I", 0x54)
        image[0x70:0x78] = bytes((0x09, 0, 0, 0)) + pack("<I", 0x58)
        sites = {0x2010: (0x10, 0x20, 0x60), 0x2030: (0x30, 0x40, 0x70)}

        def locate(pc):
            return FrameSite(0x2000, sites[pc], lambda at, size: image[at:at + size], lambda *_: None)

        def invoke(frame, record, target_pc=0):
            calls.append((frame.context.rip, record.flags, target_pc))
            return 0 if frame.context.rip == 0x2030 else 1

        initial = Caller(0x2010, 0x1000, {})
        stack = pack("<QQ", 0x2030, 0)
        record = linux_fault(4, 2, initial.rip)
        calls = []
        chosen = search_fault(record, initial, locate, invoke, stack_base=0x1000, stack=stack)
        self.assertEqual(chosen.context.rip, 0x2030)
        self.assertEqual(calls, [(0x2010, 0, 0), (0x2030, 0, 0)])
        frames = walk_guest_stack(initial, locate, stack_base=0x1000, stack=stack)
        calls.clear()
        unwind_to(record, frames, None, invoke)
        unwind_to(record, frames, 0, invoke, target_pc=0x2012)
        self.assertEqual(calls, [(0x2010, 6, 0), (0x2010, 0x22, 0x2012)])
        with self.assertRaisesRegex(ValueError, "unwind target"):
            unwind_to(record, frames, len(frames), invoke, target_pc=0x2012)
        with self.assertRaisesRegex(ValueError, "search disposition"):
            search_fault(replace(record, flags=1), initial, locate, invoke, stack_base=0x1000, stack=stack)
