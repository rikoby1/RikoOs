import ctypes
import struct
import sys
import unittest

from runtime.amd64_unwind import decode_unwind_info, unwind_epilogue, unwind_prologue_or_body


PUSH_AND_ALLOC = bytes((1, 5, 2, 0, 5, 0x42, 1, 0x30))
RETURN = 0x140001234
SAVED_RBX = 0x23456789


class UnwindTests(unittest.TestCase):
    def test_body_and_partial_prologue_restore_caller(self):
        recipe = decode_unwind_info(PUSH_AND_ALLOC)
        stack = bytearray(56)
        struct.pack_into("<QQ", stack, 40, SAVED_RBX, RETURN)
        for pc, rsp, saved in ((0, 0x1028 + 8, None), (1, 0x1028, SAVED_RBX),
                               (5, 0x1000, SAVED_RBX), (10, 0x1000, SAVED_RBX)):
            with self.subTest(pc=pc):
                result = unwind_prologue_or_body(recipe, pc_offset=pc, rsp=rsp, registers={},
                                                 stack_base=0x1000, stack=stack)
                self.assertEqual((result.rip, result.rsp, result.registers.get(3)), (RETURN, 0x1038, saved))

    def test_frame_register_and_memory_saved_register(self):
        # SAVE_RSI at frame+16, SET_FPREG with RBP=frame+16, ALLOC 32, PUSH RBP.
        recipe = decode_unwind_info(bytes((1, 10, 5, 0x15, 10, 0x64, 2, 0,
                                           6, 3, 3, 0x32, 1, 0x50, 0, 0)))
        stack = bytearray(96)
        struct.pack_into("<Q", stack, 32, 0x1234)
        struct.pack_into("<QQ", stack, 48, 0xabcd, RETURN)
        result = unwind_prologue_or_body(recipe, pc_offset=50, rsp=0x1000, registers={5: 0x1020},
                                         stack_base=0x1000, stack=stack)
        self.assertEqual((result.rip, result.rsp, result.registers), (RETURN, 0x1040, {5: 0xabcd, 6: 0x1234}))

    def test_unsupported_and_truncated_recipes_and_outside_stack(self):
        for data in (b"", bytes((9, 0, 0, 0)), bytes((1, 1, 1, 0, 1, 0x41, 0, 0)),
                     bytes((1, 5, 2, 0, 1, 0x30, 5, 0x42))):
            with self.subTest(data=data), self.assertRaises(ValueError):
                decode_unwind_info(data)
        with self.assertRaisesRegex(ValueError, "outside the stack"):
            unwind_prologue_or_body(decode_unwind_info(PUSH_AND_ALLOC), pc_offset=9, rsp=0x1000,
                                    registers={}, stack_base=0x1000, stack=bytes(8))

    @unittest.skipUnless(sys.platform == "win32" and ctypes.sizeof(ctypes.c_void_p) == 8,
                         "Windows AMD64 unwind reference required")
    def test_matches_windows_rtl_virtual_unwind(self):
        class RuntimeFunction(ctypes.Structure):
            _fields_ = [("begin", ctypes.c_uint32), ("end", ctypes.c_uint32), ("unwind", ctypes.c_uint32)]

        api = ctypes.WinDLL("ntdll").RtlVirtualUnwind
        api.argtypes = [ctypes.c_uint32, ctypes.c_uint64, ctypes.c_uint64, ctypes.POINTER(RuntimeFunction),
                        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint64),
                        ctypes.c_void_p]
        api.restype = ctypes.c_void_p

        code = ctypes.create_string_buffer(256)
        base = ctypes.addressof(code)
        # push rbx; sub rsp, 40; body with nops; add rsp, 40; pop rbx; ret.
        instructions = bytes.fromhex("53 48 83 ec 28 90 90 90 48 83 c4 28 5b c3")
        ctypes.memmove(base + 0x20, instructions, len(instructions))
        ctypes.memmove(base + 0x80, PUSH_AND_ALLOC, len(PUSH_AND_ALLOC))
        entry = RuntimeFunction(0x20, 0x20 + len(instructions), 0x80)
        stack = ctypes.create_string_buffer(56)
        stack_base = ctypes.addressof(stack)
        struct.pack_into("<QQ", stack, 40, SAVED_RBX, RETURN)

        storage = ctypes.create_string_buffer(1248)
        aligned = (ctypes.addressof(storage) + 15) & ~15
        context = (ctypes.c_uint8 * 1232).from_address(aligned)
        for pc, rsp_delta in ((0, 48), (1, 40), (6, 0), (8, 0), (12, 40), (13, 48)):
            with self.subTest(pc=pc):
                rsp = stack_base + rsp_delta
                struct.pack_into("<I", context, 48, 0x0010000b)  # AMD64 control and integer context.
                rbx = SAVED_RBX if pc == 13 else 0
                struct.pack_into("<QQ", context, 144, rbx, rsp)  # RBX, RSP.
                struct.pack_into("<Q", context, 248, base + 0x20 + pc)
                handler_data, establisher = ctypes.c_void_p(), ctypes.c_uint64()
                handler = api(0, base, base + 0x20 + pc, ctypes.byref(entry), aligned,
                              ctypes.byref(handler_data), ctypes.byref(establisher), None)
                self.assertIsNone(handler)
                oracle_rbx, oracle_rsp = struct.unpack_from("<QQ", context, 144)
                oracle_rip, = struct.unpack_from("<Q", context, 248)
                values = dict(rsp=rsp, registers={3: rbx}, stack_base=stack_base, stack=stack.raw)
                if pc < 8:
                    result = unwind_prologue_or_body(decode_unwind_info(PUSH_AND_ALLOC), pc_offset=pc, **values)
                else:
                    result = unwind_epilogue(instructions[pc:], **values)
                self.assertEqual((result.rip, result.rsp, result.registers[3]),
                                 (oracle_rip, oracle_rsp, oracle_rbx))


    def test_epilogue_extended_pop_and_malformed_sequences(self):
        stack = struct.pack("<QQ", SAVED_RBX, RETURN)
        options = dict(rsp=0x1000, registers={}, stack_base=0x1000, stack=stack)
        result = unwind_epilogue(bytes.fromhex("41 5f c3"), **options)
        self.assertEqual((result.rip, result.rsp, result.registers), (RETURN, 0x1010, {15: SAVED_RBX}))
        for code in ("48 83 c4", "48 83 c4 f8 c3", "58 c3", "41", "90 c3", "53"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                unwind_epilogue(bytes.fromhex(code), **options)
