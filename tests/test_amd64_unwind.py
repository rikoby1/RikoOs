import ctypes
import struct
import sys
import unittest

from runtime.amd64_unwind import (Caller, FrameSite, decode_unwind_info, resolve_unwind_chain,
                                  unwind_epilogue, unwind_guest_function, unwind_prologue_or_body, walk_guest_stack)


PUSH_AND_ALLOC = bytes((1, 5, 2, 0, 5, 0x42, 1, 0x30))
RETURN = 0x140001234
SAVED_RBX = 0x23456789
FRAME_FUNCTION = bytes.fromhex("55 48 83 ec 28 48 8d 6c 24 20 90 48 8d 65 08 5d f3 c3")
FRAME_UNWIND = bytes((1, 10, 3, 0x25, 10, 3, 5, 0x42, 1, 0x50, 0, 0))


class UnwindTests(unittest.TestCase):
    def test_frame_register_epilogue_restores_from_owned_stack(self):
        image = bytearray(0x100)
        image[0x20:0x20 + len(FRAME_FUNCTION)] = FRAME_FUNCTION
        image[0x80:0x80 + len(FRAME_UNWIND)] = FRAME_UNWIND
        site = FrameSite(0x400000, (0x20, 0x20 + len(FRAME_FUNCTION), 0x80),
                         lambda rva, size: image[rva:rva + size], lambda begin, end: None)
        stack = bytearray(80)
        struct.pack_into("<QQ", stack, 56, SAVED_RBX, RETURN)
        cursor = Caller(0x40002b, 0x1000, {5: 0x1030})
        caller, handler, frame = unwind_guest_function(cursor, site, stack_base=0x1000, stack=stack)
        self.assertEqual((caller.rip, caller.rsp, caller.registers[5]), (RETURN, 0x1048, SAVED_RBX))
        self.assertEqual(caller.integer_slots, {5: 0x1038})
        self.assertIsNone(handler)
        self.assertEqual(frame, 0x1010)
        for invalid in ({}, {5: 0xff0}, {5: 0x1050}):
            with self.subTest(registers=invalid), self.assertRaises(ValueError):
                unwind_guest_function(Caller(cursor.rip, cursor.rsp, invalid), site, stack_base=0x1000, stack=stack)
        image[0x2d] = 0x63  # LEA uses RBX, which does not match the recorded frame register.
        with self.assertRaisesRegex(ValueError, "epilogue"):
            unwind_guest_function(cursor, site, stack_base=0x1000, stack=stack)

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

    def test_xmm_near_and_far_save_preserve_all_bits(self):
        saved = bytes.fromhex("67452301efcdab89f0debc9a78563412")
        for kind, register, offset in ((8, 6, 0x20), (9, 15, 0x100020)):
            with self.subTest(kind=kind):
                wide = kind == 9
                encoded_offset = struct.pack("<I" if wide else "<H", offset if wide else offset // 16)
                allocation = offset + 24
                header = bytes((1, 14, 6 if wide else 5, 0, 14, register << 4 | kind))
                recipe = decode_unwind_info(header + encoded_offset + bytes((7, 0x11))
                                            + struct.pack("<I", allocation) + (b"" if wide else b"\0\0"))
                stack = bytearray(allocation + 8)
                stack[offset:offset + 16] = saved
                struct.pack_into("<Q", stack, allocation, RETURN)
                options = dict(rsp=0x1000, stack_base=0x1000, stack=stack, registers={},
                               xmm={register: bytes(16), 12: bytes([0xa5]) * 16})
                before = unwind_prologue_or_body(recipe, pc_offset=7, **options)
                self.assertEqual(before.xmm[register], bytes(16))
                after = unwind_prologue_or_body(recipe, pc_offset=14, **options)
                self.assertEqual((after.rip, after.rsp), (RETURN, 0x1000 + allocation + 8))
                self.assertEqual(after.xmm[register], saved)
                self.assertEqual(after.xmm[12], bytes([0xa5]) * 16)
                with self.assertRaisesRegex(ValueError, "outside the stack"):
                    unwind_prologue_or_body(recipe, pc_offset=14, **dict(options, stack=stack[:offset + 15]))

        for malformed in (bytes((1, 4, 2, 0, 4, 0x58, 1, 0)),
                          bytes((1, 4, 3, 0, 4, 0x69, 1, 0, 0, 0, 0, 0))):
            with self.assertRaises(ValueError):
                decode_unwind_info(malformed)

    def test_unsupported_and_truncated_recipes_and_outside_stack(self):
        for data in (b"", bytes((9, 0, 0, 0)), bytes((1, 1, 1, 0, 1, 0x41, 0, 0)),
                     bytes((1, 5, 2, 0, 1, 0x30, 5, 0x42))):
            with self.subTest(data=data), self.assertRaises(ValueError):
                decode_unwind_info(data)
        with self.assertRaisesRegex(ValueError, "outside the stack"):
            unwind_prologue_or_body(decode_unwind_info(PUSH_AND_ALLOC), pc_offset=9, rsp=0x1000,
                                    registers={}, stack_base=0x1000, stack=bytes(8))

    def test_resolves_chained_handler_metadata_and_rejects_invalid_records(self):
        image = bytearray(0x800)
        image[0x200:0x210] = bytes((0x21, 0, 0, 0)) + struct.pack("<III", 0x400, 0x440, 0x210)
        image[0x210:0x218] = bytes((0x19, 0, 0, 0)) + struct.pack("<I", 0x480)

        def read(rva, size):
            if not 0x200 <= rva < rva + size <= 0x220:
                raise ValueError("unbacked fixture")
            return image[rva:rva + size]

        def executable(begin, end):
            if not 0x400 <= begin < end <= 0x500:
                raise ValueError("non-executable fixture")

        child = (0x440, 0x470, 0x200)
        result = resolve_unwind_chain(child, read, executable)
        self.assertEqual((result.records, result.handler_flags, result.handler_rva, result.handler_data_rva),
                         (2, 3, 0x480, 0x218))

        cases = ((0x200, 0x29, "flags"), (0x213, 0x15, "frame differs"), (0x20c, 0x00, "Cyclic"),
                 (0x214, 0x00, "non-executable"))
        for rva, byte, message in cases:
            with self.subTest(message=message):
                original = image[rva]
                image[rva] = byte
                if rva == 0x214:
                    image[0x215] = 0
                with self.assertRaisesRegex(ValueError, message):
                    resolve_unwind_chain(child, read, executable)
                image[rva] = original
                if rva == 0x214:
                    image[0x215] = 4

    def test_walk_cross_module_chained_frame_leaf_and_epilogue(self):
        main, dll = 0x140000000, 0x180000000
        code = bytearray(b"\x90" * 0x300)
        # Chained region saves RSI, primary region previously allocated 16 bytes.
        code[0x100:0x114] = bytes((0x21, 4, 2, 0, 4, 0x64, 1, 0)) + struct.pack(
            "<III", 0x20, 0x40, 0x114,
        )
        code[0x114:0x120] = bytes((0x19, 4, 1, 0, 4, 0x12, 0, 0)) + struct.pack("<I", 0x90)
        code[0x73:0x78] = bytes.fromhex("48 83 c4 08 c3")
        code[0x120:0x128] = bytes((1, 4, 1, 0, 4, 2, 0, 0))

        def read(at, size):
            return bytes(code[at:at + size])

        def executable(begin, end):
            if not 0 <= begin < end <= 0x100:
                raise ValueError("not code")

        def locate(pc):
            sites = {
                main + 0x48: (main, (0x40, 0x60, 0x100)),
                dll + 0x30: (dll, None),
                dll + 0x73: (dll, (0x60, 0x80, 0x120)),
            }
            if pc in sites:
                base, function = sites[pc]
                return FrameSite(base, function, read, executable)
            return None

        stack = struct.pack("<6Q", 0, 99, dll + 0x30, dll + 0x73, 0, 0)
        initial = Caller(main + 0x48, 0x1000, {})
        frames = walk_guest_stack(initial, locate, stack_base=0x1000, stack=stack)
        self.assertEqual([frame.image_base for frame in frames], [main, dll, dll])
        self.assertEqual([frame.context.rsp for frame in frames], [0x1000, 0x1018, 0x1020])
        self.assertEqual(frames[0].handler.handler_rva, 0x90)
        self.assertEqual(frames[1].context.registers[6], 99)
        self.assertIsNone(frames[2].handler)
        with self.assertRaisesRegex(ValueError, "depth exceeded"):
            walk_guest_stack(initial, locate, stack_base=0x1000, stack=stack, max_frames=2)
        with self.assertRaisesRegex(ValueError, "outside the stack"):
            walk_guest_stack(initial, locate, stack_base=0x1000, stack=stack[:24])
        with self.assertRaisesRegex(ValueError, "outside owned"):
            walk_guest_stack(Caller(1, 0x1000, {}), locate, stack_base=0x1000, stack=stack)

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

        # A frame-pointer epilogue must tolerate a dynamic stack below the fixed frame.
        ctypes.memmove(base + 0x20, FRAME_FUNCTION, len(FRAME_FUNCTION))
        ctypes.memmove(base + 0x80, FRAME_UNWIND, len(FRAME_UNWIND))
        entry.end = 0x20 + len(FRAME_FUNCTION)
        stack = ctypes.create_string_buffer(80)
        rsp = ctypes.addressof(stack)
        struct.pack_into("<QQ", stack, 56, SAVED_RBX, RETURN)
        pc = base + 0x2b
        struct.pack_into("<Q", context, 152, rsp)
        struct.pack_into("<Q", context, 160, rsp + 48)
        struct.pack_into("<Q", context, 248, pc)
        self.assertIsNone(api(0, base, pc, ctypes.byref(entry), aligned,
                              ctypes.byref(handler_data), ctypes.byref(establisher), None))
        result = unwind_epilogue(FRAME_FUNCTION[11:], rsp=rsp, registers={5: rsp + 48},
                                 stack_base=rsp, stack=stack.raw, frame_register=5)
        self.assertEqual((result.rip, result.rsp, result.registers[5]), (
            struct.unpack_from("<Q", context, 248)[0], struct.unpack_from("<Q", context, 152)[0],
            struct.unpack_from("<Q", context, 160)[0],
        ))
        self.assertEqual(establisher.value, rsp + 16)

        ret_imm = FRAME_FUNCTION[:-2] + bytes.fromhex("c2 10 00")
        ctypes.memmove(base + 0x20, ret_imm, len(ret_imm))
        entry.end = 0x20 + len(ret_imm)
        struct.pack_into("<QQ", context, 152, rsp, rsp + 48)
        struct.pack_into("<Q", context, 248, pc)
        self.assertIsNone(api(0, base, pc, ctypes.byref(entry), aligned,
                              ctypes.byref(handler_data), ctypes.byref(establisher), None))
        result = unwind_epilogue(ret_imm[11:], rsp=rsp, registers={5: rsp + 48},
                                 stack_base=rsp, stack=stack.raw, frame_register=5)
        self.assertEqual(result.rsp, struct.unpack_from("<Q", context, 152)[0])
        self.assertEqual(result.rsp, rsp + 72)


    @unittest.skipUnless(sys.platform == "win32" and ctypes.sizeof(ctypes.c_void_p) == 8,
                         "Windows AMD64 unwind reference required")
    def test_xmm_save_matches_windows_rtl_virtual_unwind(self):
        class RuntimeFunction(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint32) for name in ("begin", "end", "unwind")]

        api = ctypes.WinDLL("ntdll").RtlVirtualUnwind
        api.argtypes = [ctypes.c_uint32, ctypes.c_uint64, ctypes.c_uint64, ctypes.POINTER(RuntimeFunction),
                        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint64),
                        ctypes.c_void_p]
        api.restype = ctypes.c_void_p
        image = ctypes.create_string_buffer(256)
        base = ctypes.addressof(image)
        # sub rsp, 0x38; movaps [rsp+0x20], xmm6; nop; int3.
        instructions = bytes.fromhex("48 83 ec 38 0f 29 74 24 20 90 cc")
        raw = bytes((1, 9, 3, 0, 9, 0x68, 2, 0, 4, 0x62, 0, 0))
        ctypes.memmove(base + 0x20, instructions, len(instructions))
        ctypes.memmove(base + 0x80, raw, len(raw))
        entry = RuntimeFunction(0x20, 0x20 + len(instructions), 0x80)
        stack = ctypes.create_string_buffer(80)
        rsp = (ctypes.addressof(stack) + 15) & ~15
        saved = bytes(range(16))
        ctypes.memmove(rsp + 32, saved, len(saved))
        ctypes.memmove(rsp + 56, struct.pack("<Q", RETURN), 8)
        storage = ctypes.create_string_buffer(1248)
        aligned = (ctypes.addressof(storage) + 15) & ~15
        context = (ctypes.c_uint8 * 1232).from_address(aligned)
        pc = base + 0x29
        struct.pack_into("<I", context, 48, 0x0010000b)
        struct.pack_into("<Q", context, 152, rsp)
        struct.pack_into("<Q", context, 248, pc)
        handler_data, establisher = ctypes.c_void_p(), ctypes.c_uint64()
        self.assertIsNone(api(0, base, pc, ctypes.byref(entry), aligned,
                              ctypes.byref(handler_data), ctypes.byref(establisher), None))
        actual = unwind_prologue_or_body(decode_unwind_info(raw), pc_offset=9, rsp=rsp, registers={},
                                         stack_base=rsp, stack=ctypes.string_at(rsp, 64))
        self.assertEqual(actual.xmm[6], bytes(context[0x200:0x210]))
        self.assertEqual(actual.xmm[6], saved)
        self.assertEqual(actual.rip, struct.unpack_from("<Q", context, 248)[0])
        self.assertEqual(actual.rsp, struct.unpack_from("<Q", context, 152)[0])

    def test_epilogue_extended_pop_and_malformed_sequences(self):
        stack = struct.pack("<QQ", SAVED_RBX, RETURN)
        options = dict(rsp=0x1000, registers={}, stack_base=0x1000, stack=stack)
        result = unwind_epilogue(bytes.fromhex("41 5f c3"), **options)
        self.assertEqual((result.rip, result.rsp, result.registers), (RETURN, 0x1010, {15: SAVED_RBX}))
        immediate_return = unwind_epilogue(bytes.fromhex("41 5f c2 10 00"), **options)
        self.assertEqual(immediate_return, result)
        for code in ("48 83 c4", "48 83 c4 f8 c3", "58 c3", "41", "90 c3", "53", "c2 10"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                unwind_epilogue(bytes.fromhex(code), **options)
