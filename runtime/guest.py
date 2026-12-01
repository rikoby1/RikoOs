"""Explicit bindings and selected host implementations for a synthetic x64 guest."""
from dataclasses import dataclass
from itertools import chain
import os
import secrets
import struct
import threading
import time

from .pe_image import Import

DEFAULT_AMD64_COOKIE = 0x2B992DDFA232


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


def security_cookie_rva(image):
    config = image.load_config
    if not config or config.security_cookie_rva is None:
        return None
    rva = config.security_cookie_rva
    writable = any(section.flags & 0x80000000 and not section.flags & 0x20000000
                   and section.rva <= rva <= section.rva + section.virtual_size - 8
                   for section in image.sections)
    if not writable or rva % 8 or not 0 <= rva <= image.size - 8:
        raise ValueError("Invalid PE security cookie destination")
    iat_targets = (item.iat_rva for item in chain(image.imports, image.delay_imports))
    targets = chain(image.relocations, iat_targets)
    if any(rva - 7 <= target < rva + 8 for target in targets):
        raise ValueError("PE security cookie overlaps relocation or IAT data")
    if image.tls:
        tls = image.tls
        if rva - 3 <= tls.index_rva < rva + 8 or (
                tls.template_rva is not None and tls.template_size
                and tls.template_rva < rva + 8 and rva < tls.template_rva + tls.template_size):
            raise ValueError("PE security cookie overlaps TLS metadata")
    return rva


def install_security_cookie(mapped, rva):
    """Seed the mapped AMD64 /GS cookie before entering any guest initializer."""
    if type(mapped) is not bytearray or rva % 8 or not 0 <= rva <= len(mapped) - 8:
        raise ValueError("Invalid mapped PE cookie destination")
    value = secrets.randbits(48)
    while value in (0, DEFAULT_AMD64_COOKIE):
        value = secrets.randbits(48)
    struct.pack_into("<Q", mapped, rva, value)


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
