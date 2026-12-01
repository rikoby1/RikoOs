"""Bounded RtlVirtualUnwind for runtime-owned mappings and a live guest stack."""
import ctypes
import struct

from .amd64_unwind import FrameSite
from .native_image import check_code_targets
from .seh_snapshot import CONTEXT_POINTER_BYTES, virtual_unwind_snapshot


class LiveUnwind:
    def __init__(self, gateway, images, bases):
        self.images = {bases[name]: item for name, item in images.items()}
        self.snapshot = gateway.riko_snapshot_live_unwind_stack
        self.snapshot.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
        self.snapshot.restype = ctypes.c_size_t

    def invoke(self, mode, base, pc, function, context, data, frame, pointers):
        # The native thunk verifies the function entry identity and all output spans.
        image, mapped = self.images[base]

        def read(rva, size):
            if not any(section.flags & 0x40000000
                       and section.rva <= rva
                       and rva + size <= section.rva + min(section.raw_size, section.virtual_size)
                       for section in image.sections):
                raise ValueError("Unwind metadata or code crosses a file-backed section")
            return mapped[rva:rva + size]

        recipe = struct.unpack("<III", read(function - base, 12))
        site = FrameSite(base, recipe, read, lambda start, end: check_code_targets(image, start, end - 1))
        raw = bytearray(ctypes.string_at(context, 1232))
        rsp, = struct.unpack_from("<Q", raw, 152)
        struct.pack_into("<Q", raw, 248, pc)
        stack = ctypes.create_string_buffer(64 * 1024)
        length = self.snapshot(rsp, stack, len(stack))
        if not length:
            raise ValueError("CONTEXT RSP is outside the active guest stack")
        slots = bytearray(ctypes.string_at(pointers, CONTEXT_POINTER_BYTES)) if pointers else None
        result, handler, metadata, establisher = virtual_unwind_snapshot(
            raw, site, handler_type=mode, stack_base=rsp, stack=stack[:length], context_pointers=slots,
        )
        ctypes.memmove(context, bytes(result), len(result))
        ctypes.c_uint64.from_address(data).value = metadata
        ctypes.c_uint64.from_address(frame).value = establisher
        if slots is not None:
            ctypes.memmove(pointers, bytes(slots), len(slots))
        return handler
