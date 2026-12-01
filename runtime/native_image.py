"""Page permissions for mapped x86-64 PE fixtures."""
from contextlib import ExitStack, contextmanager
import ctypes
from graphlib import CycleError, TopologicalSorter
from itertools import groupby
import mmap
import os

from .guest import patch_image, resolve_imports
from .module_calls import LoadedModule, MAX_DYNAMIC_MODULES

READ = 1
WRITE = 2
EXECUTE = 4
PAGE = mmap.PAGESIZE


def check_code_targets(image, *targets):
    """Reject callbacks and entry points outside file-backed executable sections."""
    for rva in targets:
        if not any(
            section.flags & 0x20000000 and not section.flags & 0x80000000
            and section.rva <= rva < section.rva + min(section.virtual_size, section.raw_size)
            for section in image.sections
        ):
            raise ValueError(f"Invalid PE code target {rva:#x}")


def page_permissions(image):
    """Plan final permissions. Fail if sections with different rights share a page."""
    pages = {}

    def add(rva, size, permission):
        if not size:
            return
        for page in range(rva // PAGE, (rva + size - 1) // PAGE + 1):
            if pages.setdefault(page, permission) != permission:
                raise ValueError("Incompatible PE sections share a page")

    add(0, image.header_size, READ)
    for section in image.sections:
        writable = bool(section.flags & 0x80000000)
        executable = bool(section.flags & 0x20000000)
        if writable and executable:
            raise ValueError("Writable executable PE section")
        permission = READ | (WRITE if writable else 0) | (EXECUTE if executable else 0)
        add(section.rva, section.virtual_size, permission)

    for _, group in groupby(sorted(pages), key=lambda page: pages[page]):
        start = previous = next(group)
        for page in group:
            if page != previous + 1:
                yield start * PAGE, (previous + 1 - start) * PAGE, pages[start]
                start = page
            previous = page
        yield start * PAGE, (previous + 1 - start) * PAGE, pages[start]


@contextmanager
def _allocate(length):
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32]
        kernel.VirtualAlloc.restype = ctypes.c_void_p
        kernel.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32]
        kernel.VirtualFree.restype = ctypes.c_int
        kernel.VirtualProtect.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32,
                                          ctypes.POINTER(ctypes.c_uint32)]
        kernel.VirtualProtect.restype = ctypes.c_int
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.FlushInstructionCache.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        kernel.FlushInstructionCache.restype = ctypes.c_int

        address = kernel.VirtualAlloc(None, length, 0x3000, 0x04)
        if not address:
            raise ctypes.WinError(ctypes.get_last_error())

        def protect(offset, size, flags):
            protection = {0: 0x01, READ: 0x02, READ | WRITE: 0x04, READ | EXECUTE: 0x20}
            old = ctypes.c_uint32()
            if not kernel.VirtualProtect(address + offset, size, protection[flags], ctypes.byref(old)):
                raise ctypes.WinError(ctypes.get_last_error())

        def flush():
            if not kernel.FlushInstructionCache(kernel.GetCurrentProcess(), address, length):
                raise ctypes.WinError(ctypes.get_last_error())

        try:
            yield address, protect, flush
        finally:
            kernel.VirtualFree(address, 0, 0x8000)
    else:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.mprotect.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
        libc.mprotect.restype = ctypes.c_int
        with mmap.mmap(-1, length, flags=mmap.MAP_PRIVATE, prot=mmap.PROT_READ | mmap.PROT_WRITE) as region:
            address = ctypes.addressof(ctypes.c_char.from_buffer(region))

            def protect(offset, size, flags):
                if libc.mprotect(address + offset, size, flags) != 0:
                    err = ctypes.get_errno()
                    raise OSError(err, os.strerror(err))

            # x86-64 has coherent instruction and data caches.
            yield address, protect, lambda: None


@contextmanager
def load_fixture(image, mapped, prepare):
    """Install and seal a trusted, synthetic PE fixture. Yields its base address."""
    if type(mapped) is not bytearray or len(mapped) != image.size or not image.size:
        raise ValueError("Expected an image-sized bytearray")
    ranges = tuple(page_permissions(image))
    length = ((image.size + PAGE - 1) // PAGE) * PAGE
    with _allocate(length) as (address, protect, flush):
        prepare(address)
        if len(mapped) != image.size:
            raise ValueError("Preparation changed the mapped image size")
        source = (ctypes.c_ubyte * len(mapped)).from_buffer(mapped)
        ctypes.memmove(address, source, len(mapped))
        protect(0, length, 0)
        for offset, size, flags in ranges:
            protect(offset, size, flags)
        flush()
        yield address


@contextmanager
def load_fixture_libraries(libraries):
    """Bind and seal an explicit set of owned synthetic DLL images without calling guest code."""
    images = {name.casefold(): (image, mapped) for name, image, mapped in libraries}
    if len(images) != len(libraries) or len(images) > MAX_DYNAMIC_MODULES:
        raise ValueError("Duplicate or oversized fixture library set")

    dependencies, targets = {}, {}
    for name, (image, mapped) in images.items():
        if type(mapped) is not bytearray or len(mapped) != image.size or not image.size:
            raise ValueError(f"Invalid fixture image for {name}")
        if image.delay_imports:
            raise ValueError(f"Unsupported delayed fixture imports in {name}")
        exports = {}
        for item in image.imports:
            provider = item.dll.casefold()
            symbol = item.symbol if item.symbol is not None else item.ordinal
            if provider not in images:
                raise ValueError(f"Fixture dependency {provider} required by {name} is unregistered")
            target = (images[provider][0].exports or {}).get(symbol)
            if target is None or target.rva is None:
                raise ValueError(f"Fixture dependency {provider}!{symbol} required by {name} has no direct export")
            check_code_targets(images[provider][0], target.rva)
            exports[provider, symbol] = target.rva
        dependencies[name] = tuple(dict.fromkeys(provider for provider, _ in exports))
        targets[name] = exports

    try:
        order = tuple(TopologicalSorter(dependencies).static_order())
    except CycleError as error:
        raise ValueError("Cyclic fixture imports") from error

    bases, loaded = {}, []
    with ExitStack() as stack:
        for name in order:
            image, mapped = images[name]
            mapped = mapped.copy()
            exports = {(provider, symbol): bases[provider] + rva
                       for (provider, symbol), rva in targets[name].items()}
            bindings = resolve_imports(image.imports, exports)
            base = stack.enter_context(load_fixture(
                image, mapped, lambda address: patch_image(mapped, image, address, bindings),
            ))
            bases[name] = base
            loaded.append(LoadedModule(name, base, image, dependencies=dependencies[name]))
        yield tuple(loaded)
