"""Synthetic xmem physical reservation ABI backed by host-owned guest pages."""
import struct


class PhysicalCalls:
    def __init__(self, memory, base, pages):
        self.memory = memoryview(memory)
        if self.memory.readonly or self.memory.ndim != 1 or self.memory.itemsize != 1 or not self.memory.c_contiguous:
            raise TypeError("A writable byte region is required")
        self.base = base
        self.pages = pages
        self.exports = {
            ("xmem.dll", "XMemAllocatePhysicalPages"): self.allocate,
            ("xmem.dll", "XMemFreePhysicalPages"): self.free,
        }

    def _span(self, address, size):
        offset = address - self.base
        if not address or not 0 <= offset <= len(self.memory) or size > len(self.memory) - offset:
            raise ValueError("Physical call pointer outside guest memory")
        return self.memory[offset:offset + size]

    def allocate(self, flags, count_address, ids_address):
        if flags:
            return 0
        try:
            count, = struct.unpack("<Q", self._span(count_address, 8))
            if not 0 < count <= self.pages.max_reserved:
                return 0
            if ids_address < count_address + 8 and count_address < ids_address + count * 8:
                return 0
            output = self._span(ids_address, count * 8)
            ids = self.pages.allocate(count)
        except (ValueError, MemoryError):
            return 0
        for index, page in enumerate(ids):
            struct.pack_into("<Q", output, index * 8, page)
        return 1

    def free(self, count, ids_address):
        if not 0 < count <= self.pages.max_reserved:
            return 0
        try:
            ids = [page for (page,) in struct.iter_unpack("<Q", self._span(ids_address, count * 8))]
            self.pages.free(ids)
        except (ValueError, MemoryError):
            return 0
        return 1
