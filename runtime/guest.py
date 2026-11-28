"""Explicit bindings and selected host implementations for a synthetic x64 guest."""
from dataclasses import dataclass
import os
import struct
import threading
import time

from .pe_image import Import


@dataclass(frozen=True)
class Binding:
    imported: Import
    address: int


def resolve_imports(imports, exports):
    """Build a complete IAT patch list from an explicit guest stub address map."""
    bindings = []
    missing = []
    for item in imports:
        key = item.dll.lower(), item.symbol if item.symbol is not None else item.ordinal
        address = exports.get(key)
        if type(address) is not int or not 0 < address < 1 << 64:
            missing.append(key)
        else:
            bindings.append(Binding(item, address))
    if missing:
        raise ValueError(f"Unresolved guest imports ({len(missing)}): {missing[:8]}")
    return tuple(bindings)


def patch_image(mapped, image, load_base, bindings):
    """Relocate and patch a private, already mapped bytearray before guest startup."""
    if type(mapped) is not bytearray or len(mapped) != image.size:
        raise ValueError("Expected a private image-sized bytearray")
    if not 0 <= load_base <= (1 << 64) - image.size:
        raise ValueError("Invalid PE load address")
    delta = load_base - image.base
    if delta and not image.relocations:
        raise ValueError("PE image cannot be relocated")
    slots = set()
    allowed = set(image.imports + image.delay_imports)
    for binding in bindings:
        rva = binding.imported.iat_rva
        if binding.imported not in allowed or not 0 <= rva <= image.size - 8 or rva in slots:
            raise ValueError("Invalid IAT binding")
        if not 0 < binding.address < 1 << 64:
            raise ValueError("Invalid IAT address")
        slots.add(rva)

    if delta:
        for rva in image.relocations:
            value, = struct.unpack_from("<Q", mapped, rva)
            struct.pack_into("<Q", mapped, rva, (value + delta) & ((1 << 64) - 1))
    for binding in bindings:
        struct.pack_into("<Q", mapped, binding.imported.iat_rva, binding.address)


def install_tls(mapped, tls, slot):
    """Set the guest TLS index and return the initial bytes for a guest thread."""
    if type(mapped) is not bytearray or not 0 <= tls.index_rva <= len(mapped) - 4:
        raise ValueError("Invalid PE TLS index destination")
    if not 0 <= slot <= 0xffffffff or not 0 <= tls.template_size + tls.zero_fill <= 16 * 1024 * 1024:
        raise ValueError("Invalid PE TLS slot or initialization size")
    start = tls.template_rva if tls.template_rva is not None else 0
    end = start + tls.template_size
    if not 0 <= start <= end <= len(mapped) or (tls.template_rva is None and tls.template_size):
        raise ValueError("Invalid PE TLS template")
    initial = bytes(mapped[start:end]) + bytes(tls.zero_fill)
    struct.pack_into("<I", mapped, tls.index_rva, slot)
    return initial


class SystemCalls:
    """Portable host implementations, invoked through an explicit synthetic call boundary."""

    def __init__(self, write):
        self.write = write
        self.error = threading.local()
        self.start_ns = time.monotonic_ns()
        self.exports = {
            ("api-ms-win-core-processthreads-l1-1-0.dll", "GetCurrentProcessId"): os.getpid,
            ("api-ms-win-core-processthreads-l1-1-0.dll", "GetCurrentThreadId"): threading.get_native_id,
            ("api-ms-win-core-profile-l1-1-0.dll", "QueryPerformanceCounter"): self.counter,
            ("api-ms-win-core-profile-l1-1-0.dll", "QueryPerformanceFrequency"): self.frequency,
            ("api-ms-win-core-errorhandling-l1-1-0.dll", "GetLastError"): self.get_last_error,
            ("api-ms-win-core-errorhandling-l1-1-0.dll", "SetLastError"): self.set_last_error,
            ("api-ms-win-core-sysinfo-l1-1-0.dll", "GetTickCount64"): self.tick_count,
        }

    def get_last_error(self):
        return getattr(self.error, "value", 0)

    def set_last_error(self, value):
        self.error.value = value & 0xffffffff

    def counter(self, address):
        self.write(address, struct.pack("<Q", time.perf_counter_ns()))
        return 1

    def frequency(self, address):
        self.write(address, struct.pack("<Q", 1_000_000_000))
        return 1

    def tick_count(self):
        return (time.monotonic_ns() - self.start_ns) // 1_000_000
