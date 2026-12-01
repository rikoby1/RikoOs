"""Generate an original AMD64 PE fixture with imports, TLS callbacks and DIR64 fixups."""
import struct

BASE = 0x140000000


def make_fixture():
    data = bytearray(0x600)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3c, 0x80)
    struct.pack_into("<4sHHIIIHH", data, 0x80, b"PE\0\0", 0x8664, 2, 0, 0, 0, 0xf0, 2)
    optional = 0x98
    struct.pack_into("<H", data, optional, 0x20b)
    struct.pack_into("<I", data, optional + 16, 0x1040)
    struct.pack_into("<Q", data, optional + 24, BASE)
    struct.pack_into("<II", data, optional + 32, 0x1000, 0x200)
    struct.pack_into("<II", data, optional + 56, 0x3000, 0x200)
    struct.pack_into("<I", data, optional + 108, 16)
    for index, rva, size in ((1, 0x2140, 60), (5, 0x2110, 20), (9, 0x20c0, 40)):
        struct.pack_into("<II", data, optional + 112 + index * 8, rva, size)
    section = struct.Struct("<8sIIIIIIHHI")
    section.pack_into(data, 0x188, b".text", 0x200, 0x1000, 0x200, 0x200, 0, 0, 0, 0, 0x60000020)
    section.pack_into(data, 0x1b0, b".data", 0x200, 0x2000, 0x200, 0x400, 0, 0, 0, 0, 0xc0000040)

    # TLS callback: store 42 at module base + 0x2000. RCX is the module base.
    callback = bytes.fromhex("c7 81 00 20 00 00 2a 00 00 00 c3")
    data[0x200:0x200 + len(callback)] = callback
    # The second callback increments the first marker. Reverse order gives 42, not 45.
    second = bytes.fromhex("83 81 00 20 00 00 03 c3")
    data[0x220:0x220 + len(second)] = second

    # Call GetCurrentProcessId and store EAX, then pass the TLS marker through Hash.
    start = bytearray.fromhex("48 83 ec 28 ff 15")
    start += struct.pack("<i", 0x2180 - 0x104a)
    start += bytes.fromhex("89 05") + struct.pack("<i", 0x2008 - 0x1050)
    start += bytes.fromhex("8b 0d") + struct.pack("<i", 0x2000 - 0x1056)
    start += bytes.fromhex("ff 15") + struct.pack("<i", 0x2080 - 0x105c)
    start += bytes.fromhex("48 83 c4 28 c3")
    data[0x240:0x240 + len(start)] = start

    data[0x440:0x444] = b"seed"
    struct.pack_into("<IIIII", data, 0x540, 0x2090, 0, 0, 0x20a0, 0x2080)
    struct.pack_into("<IIIII", data, 0x554, 0x2190, 0, 0, 0x21a0, 0x2180)
    struct.pack_into("<Q", data, 0x490, 0x20b0)
    struct.pack_into("<Q", data, 0x590, 0x21d8)
    data[0x4a0:0x4ac] = b"fixture.dll\0"
    data[0x4b0:0x4b7] = b"\0\0Hash\0"
    dll = b"api-ms-win-core-processthreads-l1-1-0.dll\0"
    data[0x5a0:0x5a0 + len(dll)] = dll
    symbol = b"\0\0GetCurrentProcessId\0"
    data[0x5d8:0x5d8 + len(symbol)] = symbol
    struct.pack_into("<QQQQII", data, 0x4c0, BASE + 0x2040, BASE + 0x2044,
                     BASE + 0x2020, BASE + 0x20f0, 2, 0)
    struct.pack_into("<QQQ", data, 0x4f0, BASE + 0x1000, BASE + 0x1020, 0)
    struct.pack_into("<II6H", data, 0x510, 0x2000, 20, 0xa0c0, 0xa0c8, 0xa0d0, 0xa0d8, 0xa0f0, 0xa0f8)
    return bytes(data)


def _make_extended_fixture(imports, path, build_entry, *, text_size=0x200, data_size=0xa00,
                           extra_entries=()):
    template = make_fixture()
    data_offset = 0x200 + text_size
    data = bytearray(template[:0x400].ljust(data_offset, b"\0") + template[0x400:].ljust(data_size, b"\0"))
    struct.pack_into("<I", data, 0x190, text_size)  # .text virtual size
    struct.pack_into("<I", data, 0x198, text_size)  # .text raw size
    struct.pack_into("<I", data, 0x1c4, data_offset)
    struct.pack_into("<H", data, 0x86, 3)  # section count
    struct.pack_into("<I", data, 0x98 + 56, 0x4000)
    struct.pack_into("<I", data, 0x1b8, data_size)  # .data virtual size
    struct.pack_into("<I", data, 0x1c0, data_size)  # .data raw size

    def position(rva):
        return rva - 0x2000 + data_offset

    readonly_offset = len(data)
    data.extend(path.ljust(0x200, b"\0"))
    struct.pack_into("<8sIIIIIIHHI", data, 0x1d8, b".rdata", 0x200, 0x3000, 0x200,
                     readonly_offset, 0, 0, 0, 0, 0x40000040)
    groups = {}
    for dll, symbol in imports:
        groups.setdefault(dll, []).append(symbol)
    directory_size = (len(groups) + 1) * 20
    struct.pack_into("<II", data, 0x98 + 120, 0x2400, directory_size)
    cursor = 0x2400 + directory_size
    slots = {}

    def allocate(content, alignment=1):
        nonlocal cursor
        cursor = (cursor + alignment - 1) & ~(alignment - 1)
        rva = cursor
        cursor += len(content)
        if cursor > 0x2000 + data_size:
            raise ValueError("Synthetic PE import area overflow")
        data[position(rva):position(cursor)] = content
        return rva

    for number, (dll, symbols) in enumerate(groups.items()):
        name = allocate(dll.encode("ascii") + b"\0")
        values = [allocate(b"\0\0" + symbol.encode("ascii") + b"\0", 2) for symbol in symbols]
        lookup = allocate(struct.pack(f"<{len(values) + 1}Q", *values, 0), 8)
        iat = allocate(bytes(8 * (len(values) + 1)), 8)
        struct.pack_into("<IIIII", data, position(0x2400) + number * 20, lookup, 0, 0, name, iat)
        slots.update({symbol: iat + index * 8 for index, symbol in enumerate(symbols)})

    entry = 0x1040
    code = bytearray()

    def emit(hex_bytes):
        code.extend(bytes.fromhex(hex_bytes))

    def relative(opcode, target):
        emit(opcode)
        code.extend(struct.pack("<i", target - (entry + len(code) + 4)))

    def call(name):
        relative("ff 15", slots[name])

    previous_end = 0x1040
    for entry, build in ((0x1040, build_entry), *extra_entries):
        code.clear()
        build(emit, relative, call)
        if entry < previous_end or entry + len(code) > 0x1000 + text_size:
            raise ValueError("Synthetic PE entry overflow or overlap")
        start = 0x200 + entry - 0x1000
        data[start:start + len(code)] = code
        previous_end = entry + len(code)
    return bytes(data)


def make_security_cookie_fixture(*, guard_flags=0, cookie_rva=0x2008, library=False):
    """Build an AMD64 entry that checks its mapped /GS cookie."""
    from .guest import DEFAULT_AMD64_COOKIE

    def entry(emit, relative, _call):
        relative("48 8b 05", cookie_rva)
        emit("48 85 c0 74 " + ("1a" if library else "14"))  # jz failure
        emit("48 ba " + struct.pack("<Q", DEFAULT_AMD64_COOKIE).hex())
        emit("48 39 d0 74 " + ("0b" if library else "05"))  # je failure
        if library:
            emit("48 c1 e8 30 0f 94 c0 0f b6 c0 c3")  # Boolean DllMain result.
            emit("31 c0 c3")
        else:
            emit("48 c1 e8 30 c3")  # Return the upper 16 bits.
            emit("b8 01 00 00 00 c3")

    data = bytearray(_make_extended_fixture((), b"", entry))
    directories = 0x98 + 112
    struct.pack_into("<II", data, directories + 5 * 8, 0x2110, 32)
    struct.pack_into("<II", data, directories + 9 * 8, 0, 0)
    struct.pack_into("<II", data, directories + 10 * 8, 0x3040, 0x94)
    config = len(data) - 0x200 + 0x40
    struct.pack_into("<I", data, config, 0x94)
    struct.pack_into("<Q", data, config + 88, BASE + cookie_rva)
    struct.pack_into("<I", data, config + 144, guard_flags)
    struct.pack_into("<Q", data, 0x408, DEFAULT_AMD64_COOKIE)
    struct.pack_into("<IIHH", data, 0x524, 0x3000, 12, 0xa098, 0)
    if library:
        struct.pack_into("<H", data, 0x96, 0x2002)
        struct.pack_into("<II", data, directories, 0x2180, 0x80)
        template = make_export_library()
        data[0x580:0x600] = template[0x580:0x600]
        struct.pack_into("<III", data, 0x5a8, 0x1080, 0, 0x1080)
        data[0x280:0x286] = template[0x260:0x266]
    return bytes(data)


def make_security_cookie_client():
    def entry(emit, _relative, call):
        emit("48 83 ec 28")
        call("Hash")
        emit("2d 11 47 00 00 48 83 c4 28 c3")

    data = bytearray(_make_extended_fixture((("fixture.dll", "Hash"),), b"", entry))
    struct.pack_into("<II", data, 0x98 + 112 + 9 * 8, 0, 0)
    return bytes(data)


def make_file_fixture(file_symbols, *, extended_open=False):
    """Generate a PE that opens, seeks, reads and closes a synthetic file."""
    imports = (*file_symbols, ("api-ms-win-core-errorhandling-l1-1-0.dll", "GetLastError"))
    path = "D:\\sample.bin\0".encode("utf-16-le")
    if extended_open:
        path = path.ljust(0x40, b"\0") + struct.pack("<IIIIQQ", 32, 0x80, 0x08000000, 0, 0, 0)
    return _make_extended_fixture(imports, path, lambda *args: _file_entry(*args, extended_open))


def _file_entry(emit, relative, call, extended_open):
    def handle():
        relative("48 8b 0d", 0x2340)

    emit("48 83 ec 38")  # aligned shadow space and three stack arguments
    relative("48 8d 0d", 0x3000)
    emit("ba 00 00 00 80 41 b8 01 00 00 00")  # GENERIC_READ, FILE_SHARE_READ
    if extended_open:
        emit("41 b9 03 00 00 00")  # OPEN_EXISTING
        relative("48 8d 05", 0x3040)
        emit("48 89 44 24 20")  # LPCREATEFILE2_EXTENDED_PARAMETERS
        call("CreateFile2")
    else:
        emit("45 31 c9 48 c7 44 24 20 03 00 00 00")
        emit("48 c7 44 24 28 00 00 00 00 48 c7 44 24 30 00 00 00 00")
        call("CreateFileW")
    relative("48 89 05", 0x2340)

    handle()
    relative("48 8d 15", 0x2348)
    call("GetFileSizeEx")

    handle()
    emit("48 c7 c2 fc ff ff ff")  # signed distance -4
    relative("4c 8d 05", 0x2350)
    emit("41 b9 02 00 00 00")  # FILE_END
    call("SetFilePointerEx")

    def read(buffer, completed):
        handle()
        relative("48 8d 15", buffer)
        emit("41 b8 06 00 00 00")
        relative("4c 8d 0d", completed)
        emit("48 c7 44 24 20 00 00 00 00")  # synchronous read
        call("ReadFile")

    read(0x2370, 0x2358)
    handle()
    call("CloseHandle")
    relative("89 05", 0x235c)
    read(0x2378, 0x2360)  # same handle must now fail
    relative("89 05", 0x2364)
    call("GetLastError")
    emit("48 83 c4 38 c3")


def make_slist_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for target in (0x2340, 0x2351, 0x3000):
            relative("48 8d 0d", target)
            call("InitializeSListHead")
        call("GetLastError")
        emit("48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"read only", entry)


def make_folded_compare_fixture(imports, cases):
    data = bytearray()
    arguments = []
    for name, left, right, limit, _ in cases:
        encoding, terminator = ("utf-16-le", b"\0\0") if name.lstrip("_").startswith("wcs") else ("latin-1", b"\0")
        data += bytes(len(data) % 2)
        left_rva = 0x3000 + len(data)
        data += left.encode(encoding) + terminator
        right_rva = 0x3000 + len(data)
        data += right.encode(encoding) + terminator
        arguments.append((name, left_rva, right_rva, limit))

    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for index, (name, left, right, limit) in enumerate(arguments):
            relative("48 8d 0d", left)
            relative("48 8d 15", right)
            if limit is not None:
                emit("41 b8 " + struct.pack("<I", limit).hex())
            call(name)
            relative("89 05", 0x2340 + 4 * index)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, data, entry)


def make_thread_fixture(imports):
    return _make_extended_fixture(imports, b"", _thread_entry)


def _thread_entry(emit, relative, call):
    # The call frame provides shadow space and two stack-resident locals.
    emit("48 83 ec 38")
    call("GetCurrentThreadId")
    relative("89 05", 0x2340)
    call("TlsAlloc")
    emit("89 44 24 20 89 c1 48 8d 54 24 28")
    relative("48 89 15", 0x2348)
    call("TlsSetValue")
    emit("8b 4c 24 20")
    call("TlsGetValue")
    relative("48 89 05", 0x2350)
    emit("8b 4c 24 20")
    call("TlsFree")

    call("GetProcessHeap")
    emit("48 89 44 24 20 48 89 c1 ba 08 00 00 00 41 b8 10 00 00 00")
    call("HeapAlloc")
    emit("48 85 c0 75 05 48 83 c4 38 c3")  # Return early on allocation failure.
    emit("48 89 44 24 28 48 8b 08")
    relative("48 89 0d", 0x2358)
    emit("48 89 c1")
    call("QueryPerformanceFrequency")
    emit("48 8b 44 24 28 48 8b 00")
    relative("48 89 05", 0x2360)
    emit("48 8b 4c 24 20 31 d2 4c 8b 44 24 28")
    call("HeapFree")
    relative("89 05", 0x2368)
    call("GetTickCount64")
    relative("48 89 05", 0x2370)
    relative("48 8d 0d", 0x2378)
    call("GetSystemTimeAsFileTime")
    relative("48 8d 0d", 0x2380)
    call("GetSystemTimePreciseAsFileTime")
    emit("b9 14 00 00 00")
    call("Sleep")
    relative("48 8d 0d", 0x23a0)
    call("GetSystemTime")
    emit("b9 20 00 00 00 31 d2")  # Size 32, default CPU attributes.
    call("XMemAllocDefault")
    emit("48 85 c0 75 05 48 83 c4 38 c3")
    emit("c7 00 52 49 4b 4f 8b 10")  # Store and read a dword in the Xbox allocation.
    relative("89 15", 0x2388)
    emit("48 89 c1 31 d2")
    call("XMemFreeDefault")
    emit("b9 20 00 00 00 ba 01 00 00 00")
    call("XMemAllocDefault")  # Reject unverified attributes.
    relative("48 89 05", 0x2390)
    call("GetLastError")
    relative("89 05", 0x2398)
    emit("31 c0 48 83 c4 38 c3")


STORAGE_FACTORY_IMPORT = ("xcrdapi.dll", "DStorageGetFactory")
GRAPHICS_FIXTURE_IMPORT = ("riko-fixture.dll", "SubmitGraphics")
GRAPHICS_FIXTURE_CALL = 223
REGISTER_SHADER, REGISTER_TEXTURE, BIND_INDEX, BIND_PIPELINE, BIND_DESCRIPTOR, DRAW_INDEXED, PRESENT = range(1, 8)
STARTUP_CRT_IMPORTS = tuple(("api-ms-win-crt-runtime-l1-1-0.dll", symbol)
                            for symbol in ("_initterm_e", "_crt_atexit"))
STARTUP_CRT_FAILURE = 0x80004005


def make_storage_fixture(physical_imports=(), *, explicit_close=False, file_imports=(), dynamic_imports=(),
                         graphics_width=0, invalid_descriptor=False, fail_crt=False):
    path = "D:\\fixture.bin\0".encode("utf-16-le")
    factory_x2 = bytes.fromhex("119d95625fd48448a0a3f7862ea243ae")
    iunknown = bytes.fromhex("0000000000000000c000000000000046")
    file_x = bytes.fromhex("9f4f7043c6279f4a8815d16527894df4")
    queue_x1 = bytes.fromhex("0ccb023c50c0954199a1a1ce94ba33c5")
    status_x = bytes.fromhex("52d766cd8627f7449070e2a6fdad3f1b")
    identifiers = factory_x2 + bytes(16) + factory_x2 + iunknown + file_x + queue_x1 + status_x
    payload = path.ljust(0x40, b"\0") + identifiers
    if dynamic_imports:
        payload += "startup.dll\0".encode("utf-16-le") + b"Hash\0"
    def build(emit, relative, call):
        _storage_entry(emit, relative, call, physical=bool(physical_imports), explicit_close=explicit_close,
                       dynamic=bool(dynamic_imports), graphics_width=graphics_width,
                       invalid_descriptor=invalid_descriptor)

    graphics = (GRAPHICS_FIXTURE_IMPORT,) if graphics_width else ()
    crt = STARTUP_CRT_IMPORTS if dynamic_imports else ()
    image = _make_extended_fixture((STORAGE_FACTORY_IMPORT, *physical_imports, *file_imports, *dynamic_imports,
                                    *crt, *graphics), payload, build,
                                   text_size=0x800 if graphics else 0x600 if dynamic_imports else 0x400)
    if dynamic_imports:
        image = bytearray(image)
        # Initializer entry at RVA 0x1010, abort on demand. Successful exit at RVA 0x1030.
        init = (b"\xb8" + struct.pack("<I", STARTUP_CRT_FAILURE) + b"\xc3" if fail_crt
                else bytes.fromhex("c6 05 19 10 00 00 01 31 c0 c3"))
        normal_exit = bytes.fromhex("80 05 fa 0f 00 00 01 c3")
        image[0x210:0x210 + len(init)] = init
        image[0x230:0x230 + len(normal_exit)] = normal_exit
    return bytes(image)


def _storage_entry(emit, relative, call, *, physical, explicit_close, dynamic, graphics_width, invalid_descriptor):
    emit("48 83 ec 28")
    if dynamic:
        relative("8b 05", 0x2000)
        emit("83 f8 2d 74 0a b8 5a 04 07 80 48 83 c4 28 c3")  # The two EXE TLS callbacks must run first.
        relative("48 8d 0d", 0x30b0)
        call("LoadLibraryW")
        emit("48 85 c0 75 0a b8 5a 04 07 80 48 83 c4 28 c3")
        relative("48 89 05", 0x2328)
        emit("48 89 c1")
        relative("48 8d 15", 0x30c8)
        call("GetProcAddress")
        emit("48 85 c0 75 0a b8 7f 00 07 80 48 83 c4 28 c3")
        relative("48 89 05", 0x2338)
        emit("48 89 c2 b9 06 00 00 00")  # FROM_ADDRESS | UNCHANGED_REFCOUNT.
        relative("4c 8d 05", 0x2330)
        call("GetModuleHandleExW")
        emit("85 c0 75 0a b8 7e 00 07 80 48 83 c4 28 c3")
        relative("48 8b 05", 0x2330)
        relative("48 3b 05", 0x2328)
        emit("74 0a b8 7e 00 07 80 48 83 c4 28 c3")
        relative("48 8b 05", 0x2338)
        emit("ff d0 3d 11 47 00 00 74 0a b8 5a 04 07 80 48 83 c4 28 c3")
        relative("48 8d 05", 0x1010)
        relative("48 89 05", 0x2028)
        relative("48 8d 0d", 0x2028)
        relative("48 8d 15", 0x2030)
        call("_initterm_e")
        emit("85 c0 74 05 48 83 c4 28 c3")
        relative("48 8d 0d", 0x1030)
        call("_crt_atexit")
        emit("85 c0 74 0a b8 05 40 00 80 48 83 c4 28 c3")
    if physical:
        # Reject an overlapping output list before reserving two pages.
        emit("31 c9")
        relative("48 8d 15", 0x2300)
        relative("4c 8d 05", 0x2300)
        call("XMemAllocatePhysicalPages")
        relative("89 05", 0x2308)
        emit("31 c9")
        relative("48 8d 15", 0x2300)
        relative("4c 8d 05", 0x2310)
        call("XMemAllocatePhysicalPages")
        relative("89 05", 0x230c)

    relative("48 8d 0d", 0x3040)
    relative("48 8d 15", 0x3000)  # An output pointer in read-only .rdata.
    call("DStorageGetFactory")
    relative("89 05", 0x2340)
    relative("48 8d 0d", 0x3050)  # An unsupported interface.
    relative("48 8d 15", 0x2348)
    call("DStorageGetFactory")
    relative("89 05", 0x2344)
    relative("48 8d 0d", 0x3060)  # Same GUID at a different address.
    relative("48 8d 15", 0x2350)
    call("DStorageGetFactory")
    emit("85 c0 74 05 48 83 c4 28 c3")  # Return the HRESULT on failure.

    relative("48 8b 0d", 0x2350)
    relative("48 8d 15", 0x3070)
    relative("4c 8d 05", 0x22c8)
    emit("48 8b 01 ff 10")
    relative("89 05", 0x22d0)
    relative("48 8b 0d", 0x2350)
    emit("48 8b 01 ff 50 10")
    relative("89 05", 0x22d4)

    relative("48 8b 0d", 0x2350)
    emit("ba 00 00 30 01 48 8b 01 ff 50 40")  # Reject 19 MiB.
    relative("89 05", 0x22d8)
    relative("48 8b 0d", 0x2350)
    emit("ba 00 00 00 02 48 8b 01 ff 50 40")  # Title requests 32 MiB.
    relative("89 05", 0x22dc)

    relative("48 8b 0d", 0x2350)  # Factory this pointer.
    relative("48 8d 15", 0x3000)
    relative("4c 8d 05", 0x3080)
    relative("4c 8d 0d", 0x2358)
    emit("48 8b 01 ff 50 20")  # Factory vtable OpenFile.
    emit("85 c0 74 05 48 83 c4 28 c3")
    relative("48 8b 0d", 0x2350)
    relative("48 8d 15", 0x2380)
    relative("4c 8d 05", 0x3090)
    relative("4c 8d 0d", 0x2360)
    emit("48 8b 01 ff 50 50")  # CreateQueue.
    emit("85 c0 74 05 48 83 c4 28 c3")
    relative("48 8b 0d", 0x2350)
    emit("ba 01 00 00 00 45 31 c0")
    relative("4c 8d 0d", 0x30a0)
    relative("48 8d 05", 0x2368)
    emit("48 89 44 24 20 48 8b 01 ff 50 28")  # CreateStatusArray.
    emit("85 c0 74 05 48 83 c4 28 c3")

    relative("48 8b 0d", 0x2350)
    emit("ba 00 00 00 01 48 8b 01 ff 50 40")  # Reject changes while a queue exists.
    relative("89 05", 0x22e0)

    # Each returned COM object recognizes its own IID and rejects another kind.
    for source, iid, record in ((0x2358, 0x3080, 0x2240),
                                (0x2360, 0x3090, 0x2258), (0x2368, 0x30a0, 0x2270)):
        relative("48 8b 0d", source)
        relative("48 8d 15", iid)
        relative("4c 8d 05", record)
        emit("48 8b 01 ff 10")
        relative("89 05", record + 8)
        relative("48 8b 0d", source)
        emit("48 8b 01 ff 50 10")
        relative("89 05", record + 12)
        relative("48 8b 0d", source)
        relative("48 8d 15", 0x3040)  # FactoryX2 never identifies child objects.
        relative("4c 8d 05", record + 16)
        emit("48 8b 01 ff 10")
        relative("89 05", 0x2288 + (record - 0x2240) // 6)

    if explicit_close:
        relative("48 8b 0d", 0x2358)
        emit("48 8b 01 ff 50 20")  # GetHandle creates a separately closable Win32 handle.
        relative("48 89 05", 0x2210)
    relative("48 8b 05", 0x2358)
    relative("48 89 05", 0x23c0)  # Request source is the COM file pointer.
    relative("48 8b 0d", 0x2360)
    relative("48 8d 15", 0x23a0)
    emit("48 8b 01 ff 50 18")  # EnqueueRequest.
    if not explicit_close:
        relative("48 8b 0d", 0x2358)
        emit("48 8b 01 ff 50 10")  # Release the caller's file reference.
        relative("89 05", 0x2370)
    relative("48 8b 0d", 0x2360)
    relative("48 8b 15", 0x2368)
    emit("45 31 c0 48 8b 01 ff 50 20")  # EnqueueStatus.
    if explicit_close:
        for _ in range(2):
            relative("48 8b 0d", 0x2358)
            emit("48 8b 01 ff 50 18")  # File.Close must complete pending work.
        relative("48 8b 0d", 0x2358)
        emit("48 8b 01 ff 50 20")  # Closed COM object cannot issue another handle.
        relative("48 89 05", 0x2228)
        relative("48 8b 0d", 0x2358)
        emit("48 8b 01 ff 50 10")
        relative("89 05", 0x2370)
        relative("48 8b 0d", 0x2210)
        relative("48 8d 15", 0x2218)
        call("GetFileSizeEx")  # Existing Win32 handle survives File.Close.
        relative("89 05", 0x2220)
        relative("48 8b 0d", 0x2210)
        call("CloseHandle")
        relative("89 05", 0x2224)
    else:
        relative("48 8b 0d", 0x2360)
        emit("48 8b 01 ff 50 30")  # Submit.
    relative("48 8b 0d", 0x2368)
    emit("31 d2 48 8b 01 ff 50 20")  # Status HRESULT.
    if physical:
        relative("89 05", 0x237c)
        emit("b9 02 00 00 00")
        relative("48 8d 15", 0x2310)
        call("XMemFreePhysicalPages")
        relative("89 05", 0x2320)
        emit("b9 02 00 00 00")
        relative("48 8d 15", 0x2310)
        call("XMemFreePhysicalPages")  # Freeing the same handles must fail.
        relative("89 05", 0x2324)
        relative("8b 05", 0x237c)
    if graphics_width:
        commands = (
            (REGISTER_SHADER, 0, 0, 0), (REGISTER_SHADER, 1, 0, 0),
            (REGISTER_TEXTURE, 0, 0, 0), (REGISTER_TEXTURE, 1, 0, 0), (BIND_INDEX, graphics_width, 0, 0),
            (BIND_PIPELINE, 0, 0, 0), (BIND_DESCRIPTOR, 0, 0, 0),
            (DRAW_INDEXED, 3, 1, -70000 if graphics_width == 4 else -1),
            (BIND_PIPELINE, 1, 0, 0), (BIND_DESCRIPTOR, 2 if invalid_descriptor else 1, 0, 0),
            (DRAW_INDEXED, 3, 4, 0), (PRESENT, 0, 0, 0),
        )
        for command in commands:
            emit("85 c0 74 05 48 83 c4 28 c3")  # Stop at the first failed operation.
            for mov, value in zip(("b9", "ba", "41 b8", "41 b9"), command):
                emit(mov + " " + struct.pack("<i", value).hex(" "))
            call("SubmitGraphics")
    emit("48 83 c4 28 c3")


def make_static_tls_fixture():
    data = bytearray(make_fixture())
    # GS:[0x58] -> TLS vector -> module block. RCX is the callback module base.
    tls_address = "65 48 8b 04 25 58 00 00 00 8b 91 20 20 00 00 48 8b 04 d0"
    first = bytes.fromhex(tls_address + " c6 40 04 01 c3")
    second = bytes.fromhex(tls_address + " 80 40 04 02 c3")
    data[0x200:0x200 + len(first)] = first
    data[0x220:0x220 + len(second)] = second
    # Check that the callbacks saw a valid block, in order, before entry.
    code = bytearray.fromhex("65 48 8b 14 25 58 00 00 00 8b 0d")
    code += struct.pack("<i", 0x2020 - (0x1040 + len(code) + 4))
    code += bytes.fromhex(
        "48 8b 14 ca f6 c2 3f 75 0a 66 83 7a 04 03 75 03 8b 02 c3 31 c0 c3"
    )
    data[0x240:0x240 + len(code)] = code
    struct.pack_into("<I", data, 0x4e4, 7 << 20)  # IMAGE_SCN_ALIGN_64BYTES.
    return bytes(data)


def make_processor_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        call("GetCurrentThread")
        relative("48 89 05", 0x2340)
        emit("48 89 c1")
        call("GetProcessId")
        relative("89 05", 0x2348)
        call("GetCurrentProcess")
        emit("48 89 c1")
        call("GetProcessId")
        relative("89 05", 0x234c)
        for feature, rva in ((10, 0x2350), (40, 0x2354), (0x7fffffff, 0x2358)):
            emit("b9 " + struct.pack("<I", feature).hex(" "))
            call("IsProcessorFeaturePresent")
            relative("89 05", rva)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"", entry)


def make_integer_conversion_fixture(imports, cases):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for index, (name, _, base, width) in enumerate(cases):
            output = 0x2200 + index * 24
            call("_errno")
            emit("c7 00 2a 00 00 00")
            relative("48 8d 0d", 0x3000 + index * 32)
            if base is not None:
                relative("48 8d 15", output + 8)
                emit("41 b8 " + struct.pack("<i", base).hex(" "))
            call(name)
            if width == "i32":
                emit("48 98")
            if width == "u32":
                emit("89 c0")
            relative("48 89 05", output)
            call("_errno")
            emit("8b 00")
            relative("89 05", output + 16)
        emit("31 c0 48 83 c4 28 c3")

    payload = b"".join((raw + b"\0").ljust(32, b"\0") for _, raw, _, _ in cases)
    return _make_extended_fixture(imports, payload, entry, text_size=0x600)


def make_text_conversion_fixture(imports, values):
    delimiters = b" ,\0;\0\0" + "|\0+\0".encode("utf-16-le")

    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for index, (value, radix) in enumerate(values):
            output = 0x2200 + index * 48
            emit("b9 " + struct.pack("<i", value).hex(" "))
            relative("48 8d 15", output)
            emit("41 b8 " + struct.pack("<i", radix).hex(" "))
            call("_itoa")
            relative("48 89 05", output + 40)
        for index in range(4):
            for name, string, delimit, context, trace in (
                ("strtok_s", 0x2300, 0x3000 if index == 0 else 0x3003, 0x23c0, 0x2340),
                ("wcstok_s", 0x2320, 0x3006 if index == 0 else 0x300a, 0x23c8, 0x2380),
            ):
                if index == 0:
                    relative("48 8d 0d", string)
                else:
                    emit("31 c9")
                relative("48 8d 15", delimit)
                relative("4c 8d 05", context)
                call(name)
                relative("48 89 05", trace + 16 * index)
                relative("48 8b 05", context)
                relative("48 89 05", trace + 16 * index + 8)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, delimiters, entry, text_size=0x400)


def make_checked_string_fixture(imports, cases):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for index, (name, capacity, source, *count) in enumerate(cases):
            output = 0x2200 + index * 24
            call("_errno")
            emit("c7 00 4d 00 00 00")
            relative("48 8d 0d", output)
            emit("ba " + struct.pack("<I", capacity).hex(" "))
            if source is None:
                emit("45 31 c0")
            else:
                relative("4c 8d 05", 0x3000 + index * 16)
            if count:
                emit("49 b9 " + struct.pack("<q", count[0]).hex(" "))
            call(name)
            relative("89 05", output + 16)
            call("_errno")
            emit("8b 00")
            relative("89 05", output + 20)
        emit("31 c0 48 83 c4 28 c3")

    payload = b"".join((case[2] or b"").ljust(16, b"\0") for case in cases)
    return _make_extended_fixture(imports, payload, entry, text_size=0x600)


def make_wcsdup_fixture(imports, source):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        relative("48 8d 0d", 0x3000)
        call("_wcsdup")
        relative("48 89 05", 0x2340)
        emit("48 85 c0 74 13 48 89 c1 48 8b 00")
        relative("48 89 05", 0x2348)
        call("free")
        emit("31 c9")
        call("_wcsdup")
        relative("48 89 05", 0x2350)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, source, entry)


def make_decompose_math_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for name, bits, operand, out, result in (
            ("modf", 64, 0x2300, 0x2360, 0x2368),
            ("modff", 32, 0x2308, 0x2370, 0x2374),
            ("modf", 64, 0x2310, 0x2378, 0x2380),
            ("frexp", 64, 0x2318, 0x2388, 0x2390),
            ("frexp", 64, 0x2328, 0x2398, 0x23a0),
        ):
            prefix = "f2" if bits == 64 else "f3"
            relative(prefix + " 0f 10 05", operand)
            relative("48 8d 15", out)
            call(name)
            relative(prefix + " 0f 11 05", result)
        for operand, result in ((0x2320, 0x23a8), (0x2310, 0x23ac)):
            relative("f2 0f 10 05", operand)
            call("_isnan")
            relative("89 05", result)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"", entry)


def make_narrow_string_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for index, (name, left, right, count) in enumerate((
            ("strcspn", 0x2300, 0x2308, 0),
            ("strpbrk", 0x2300, 0x2308, 0),
            ("strpbrk", 0x2300, 0x230a, 0),
            ("strcpy", 0x2320, 0x2300, 0),
            ("strcat", 0x2320, 0x2310, 0),
            ("strncpy", 0x2330, 0x2300, 6),
            ("strncpy", 0x2338, 0x2300, 2),
            ("strncat", 0x2320, 0x2300, 1),
        )):
            relative("48 8d 0d", left)
            relative("48 8d 15", right)
            emit("41 b8 " + struct.pack("<I", count).hex(" "))
            call(name)
            relative("48 89 05", 0x2380 + index * 8)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"", entry)


def make_string_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for index, (name, left, right, count) in enumerate((
            ("memchr", 0x2300, 0x1ff, 3),
            ("memcmp", 0x2300, 0x2308, 2),
            ("wcsrchr", 0x2310, 0xd800, 0),
            ("strcmp", 0x2300, 0x2308, 0),
            ("strlen", 0x2300, 0, 0),
            ("strncmp", 0x2300, 0x2308, 1),
            ("wcscmp", 0x2310, 0x2320, 0),
            ("wcslen", 0x2310, 0, 0),
            ("wcsncpy", 0x2330, 0x2310, 6),
            ("wcsnlen", 0x2310, 2, 0),
            ("wcsrchr", 0x2310, 0, 0),
            ("wcsncpy", 0x2340, 0x2310, 2),
        )):
            relative("48 8d 0d", left)
            if right >= 0x2300 and name != "wcsrchr":
                relative("48 8d 15", right)
            else:
                emit("ba " + struct.pack("<I", right).hex(" "))
            emit("41 b8 " + struct.pack("<I", count).hex(" "))
            call(name)
            relative("48 89 05", 0x2380 + index * 8)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"", entry)


def make_pointer_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for source, encoded, decoded in ((None, 0x2340, 0x2348), (0x1080, 0x2350, 0x2358)):
            if source is None:
                emit("31 c9")
            else:
                relative("48 8d 0d", source)
            call("EncodePointer")
            relative("48 89 05", encoded)
            emit("48 89 c1")
            call("DecodePointer")
            relative("48 89 05", decoded)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"", entry)


def make_calendar_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        relative("48 8d 0d", 0x2340)
        call("GetLocalTime")
        for name, source, target, result in (
            ("SystemTimeToFileTime", 0x2300, 0x2350, 0x2380),
            ("FileTimeToSystemTime", 0x2350, 0x2360, 0x2384),
            ("SystemTimeToFileTime", 0x2310, 0x2358, 0x2388),
        ):
            relative("48 8d 0d", source)
            relative("48 8d 15", target)
            call(name)
            relative("89 05", result)
        call("GetLastError")
        relative("89 05", 0x238c)
        relative("48 8d 0d", 0x2390)
        call("_time64")
        relative("48 89 05", 0x2398)
        emit("48 c7 c1 00 00 00 00 48 ba ff ff ff ff ff ff ff 7f")
        call("_difftime64")
        relative("f2 0f 11 05", 0x23a0)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"", entry)


def make_virtual_memory_fixture(imports):
    return _make_extended_fixture(imports, b"", _virtual_memory_entry, text_size=0x400)


def _virtual_memory_entry(emit, relative, call):
    def query(address_slot, output, result, address_delta=""):
        call("GetCurrentProcess")
        emit("48 89 c1")
        relative("48 8b 15", address_slot)
        emit(address_delta)
        relative("4c 8d 05", output)
        emit("41 b9 30 00 00 00")
        call("VirtualQueryEx")
        relative("89 05", result)

    emit("48 83 ec 28")
    emit("31 c9 ba 00 20 00 00 41 b8 00 20 00 00 41 b9 04 00 00 00")
    call("VirtualAlloc")  # Reserve two pages.
    emit("48 85 c0 75 05 48 83 c4 28 c3")
    relative("48 89 05", 0x2340)
    query(0x2340, 0x2380, 0x237c)

    relative("48 8b 0d", 0x2340)
    call("QueryPerformanceFrequency")
    relative("89 05", 0x2350)  # Reserved memory cannot receive a host write.
    relative("48 8b 0d", 0x2340)
    emit("48 81 c1 01 10 00 00 ba 08 00 00 00 41 b8 00 10 00 00 41 b9 04 00 00 00")
    call("VirtualAlloc")  # Commit only the second page from an unaligned address.
    emit("48 85 c0 75 05 48 83 c4 28 c3")
    relative("48 89 05", 0x2348)
    query(0x2348, 0x23b0, 0x23e0, "48 ff c2")

    relative("48 8b 0d", 0x2348)
    call("QueryPerformanceFrequency")
    relative("89 05", 0x2354)
    relative("48 8b 0d", 0x2348)
    emit("48 8b 01")
    relative("48 89 05", 0x2358)

    relative("48 8b 0d", 0x2348)
    emit("ba 00 10 00 00 41 b8 00 40 00 00")
    call("VirtualFree")
    relative("89 05", 0x2360)
    relative("48 8b 0d", 0x2348)
    call("QueryPerformanceFrequency")
    relative("89 05", 0x2364)

    relative("48 8b 0d", 0x2348)
    emit("ba 00 10 00 00 41 b8 00 10 00 00 41 b9 04 00 00 00")
    call("VirtualAlloc")
    emit("48 85 c0 75 05 48 83 c4 28 c3 48 8b 00")
    relative("48 89 05", 0x2368)  # Recommitting must yield zero-filled data.
    relative("48 8b 0d", 0x2348)
    emit("31 d2 41 b8 00 80 00 00")
    call("VirtualFree")  # Only the reservation base can be released.
    relative("89 05", 0x2370)

    relative("48 8b 0d", 0x2340)
    emit("31 d2 41 b8 00 80 00 00")
    call("VirtualFree")
    relative("89 05", 0x2374)
    relative("48 8b 0d", 0x2348)
    call("QueryPerformanceFrequency")
    relative("89 05", 0x2378)
    query(0x2340, 0x2380, 0x23e4)
    emit("31 c0 48 83 c4 28 c3")


def make_crt_fixture(imports, *, failure=False):
    data = bytearray(_make_extended_fixture(imports, bytes(0x40), _crt_entry, text_size=0x400))
    for rva, delta, result in ((0x1200, 1, 0), (0x1220, 2, 23 if failure else 0), (0x1240, 4, 0)):
        add = bytes.fromhex("83 05") + struct.pack("<iB", 0x2340 - (rva + 7), delta)
        code = add + b"\xb8" + struct.pack("<I", result) + b"\xc3"
        offset = rva - 0x1000 + 0x200
        data[offset:offset + len(code)] = code
    return bytes(data)


def _crt_entry(emit, relative, call):
    emit("48 83 ec 28")
    relative("48 8d 0d", 0x3000)
    relative("48 8d 15", 0x3020)
    call("_initterm_e")
    emit("85 c0 74 05 48 83 c4 28 c3")
    relative("48 8d 0d", 0x3020)
    relative("48 8d 15", 0x3028)
    call("_initterm")

    emit("b9 08 00 00 00 ba 02 00 00 00")
    call("calloc")
    emit("48 85 c0 75 05 48 83 c4 28 c3")
    emit("48 8b 10")
    relative("48 89 15", 0x2348)
    emit("c7 00 52 49 4b 4f 48 89 c1 ba 20 00 00 00")
    call("realloc")
    emit("48 85 c0 75 05 48 83 c4 28 c3")
    emit("8b 10")
    relative("89 15", 0x2350)
    emit("48 89 c1")
    call("free")
    emit("48 c7 c1 ff ff ff ff")
    call("malloc")
    relative("48 89 05", 0x2358)
    call("_errno")
    emit("8b 00")
    relative("89 05", 0x2360)
    emit("31 c0 48 83 c4 28 c3")


def make_crt_exit_fixture(imports, *, library=False):
    def entry(emit, relative, call):
        def invoke(name, result, table=0x2320, callback=None):
            relative("48 8d 0d", table)
            if callback is not None:
                relative("48 8d 15", callback)
            call(name)
            relative("89 05", result)

        emit("48 83 ec 28")
        initialize = "_initialize_onexit_table"
        register = "_register_onexit_function"
        execute = "_execute_onexit_table"
        if library:
            emit("83 fa 01")  # DllMain reason.
            relative("0f 85", 0x1090)
            invoke(initialize, 0x2358)
            invoke(register, 0x2360, callback=0x1200)
            emit("b8 01 00 00 00 48 83 c4 28 c3")  # TRUE.
            # The attach branch occupies 68 bytes from the 0x1040 entry.
            emit("90 " * (0x50 - 68))
            invoke(execute, 0x236c)
            emit("b8 01 00 00 00 48 83 c4 28 c3")
            return

        invoke(register, 0x2350, callback=0x1200)
        invoke(initialize, 0x2354, table=0x3000)
        invoke(initialize, 0x2358)
        invoke(register, 0x235c, callback=0x2000)
        invoke(register, 0x2360, callback=0x1200)
        invoke(initialize, 0x2364)
        invoke(register, 0x2368, callback=0x1220)
        invoke(execute, 0x236c)
        invoke(execute, 0x2370)
        invoke(initialize, 0x2374)
        invoke(execute, 0x2378)
        emit("31 c0 48 83 c4 28 c3")

    data = bytearray(_make_extended_fixture(imports, b"", entry, text_size=0x400))
    if library:
        data[0x97] |= 0x20  # IMAGE_FILE_DLL.
    for rva, digit in ((0x1200, 1), (0x1220, 2)):
        # Append the callback ordinal to the decimal result.
        code = b"\x8b\x05" + struct.pack("<i", 0x2340 - (rva + 6))
        code += bytes.fromhex("6b c0 0a 83 c0") + bytes((digit,))
        code += b"\x89\x05" + struct.pack("<i", 0x2340 - (rva + 18)) + b"\xc3"
        offset = rva - 0x1000 + 0x200
        data[offset:offset + len(code)] = code
    return bytes(data)


def make_unwind_fixture(imports, *, unsorted=False):
    records = [(0x1000, 0x100a, 0x3018), (0x1040, 0x1140, 0x3018)]
    if unsorted:
        records.reverse()
    table = b"".join(struct.pack("<III", *entry) for entry in records) + bytes((1, 0, 0, 0))
    data = bytearray(_make_extended_fixture(imports, table, _unwind_entry))
    struct.pack_into("<II", data, 0x98 + 112 + 3 * 8, 0x3000, 24)
    return bytes(data)


def make_exception_startup_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        emit("48 89 e0")
        relative("48 89 05", 0x2340)
        relative("48 8d 0d", 0x2348)
        relative("48 8d 15", 0x2350)
        call("GetCurrentThreadStackLimits")
        for callback, result in ((0x1100, 0x2358), (0x1110, 0x2360), (None, 0x2368), (None, 0x2370)):
            if callback is None:
                emit("31 c9")
            else:
                relative("48 8d 0d", callback)
            call("SetUnhandledExceptionFilter")
            relative("48 89 05", result)
        emit("31 c0 48 83 c4 28 c3")

    data = bytearray(_make_extended_fixture(imports, b"", entry))
    for offset in (0x300, 0x310):
        data[offset:offset + 3] = bytes.fromhex("31 c0 c3")
    return bytes(data)


def make_unhandled_filter_fixture(imports, *, check_result=False):
    handler_rva = 0x1300 if check_result else 0x1200

    def entry(emit, relative, call):
        emit("48 83 ec 28")
        if check_result:
            relative("48 8d 05", 0x1040)
            relative("48 89 05", 0x2210)
            relative("48 89 05", 0x2500 + 248)
            relative("48 8d 05", 0x2100)
            relative("48 89 05", 0x2500 + 152)
            relative("48 8d 05", 0x2200)
            relative("48 89 05", 0x23a0)
            relative("48 8d 05", 0x2500)
            relative("48 89 05", 0x23a8)
        relative("48 8d 0d", handler_rva)
        call("SetUnhandledExceptionFilter")
        for i, (choice, flags, pointer) in enumerate((
            (1, 0, 0x23a0), (-1, 0, 0x23a0), (-1, 1, 0x23a0), (0, 0, 0x3000), (0, 0, 0x23a0),
        )):
            emit("b9 " + struct.pack("<i", choice).hex(" "))
            relative("89 0d", 0x2220)
            emit("b9 " + struct.pack("<I", flags).hex(" "))
            relative("89 0d", 0x2204)
            if i == 4:
                emit("31 c9")
                call("SetUnhandledExceptionFilter")
            emit("31 c9")
            call("SetLastError")
            relative("48 8d 0d", pointer)
            call("UnhandledExceptionFilter")
            relative("89 05", 0x2340 + i * 8)
            call("GetLastError")
            relative("89 05", 0x2344 + i * 8)
        emit("31 c0")
        if check_result:
            expected = (1, 0, -1, 0, 0, 87, 0, 998, 0, 50)
            for index, value in enumerate(expected):
                relative("8b 15", 0x2340 + index * 4)
                emit("81 f2 " + struct.pack("<i", value).hex(" ") + " 09 d0")
        emit("48 83 c4 28 c3")

    data = bytearray(_make_extended_fixture(imports, b"", entry, text_size=0x400))
    # Read and log the actual exception code, count calls, return the first information word.
    handler = bytes.fromhex("48 8b 09 8b 01 89 05")
    handler += struct.pack("<i", 0x2380 - (handler_rva + 11))
    handler += bytes.fromhex("ff 05") + struct.pack("<i", 0x2384 - (handler_rva + 17))
    handler += bytes.fromhex("8b 41 20 c3")
    start = 0x200 + handler_rva - 0x1000
    data[start:start + len(handler)] = handler
    if check_result:
        struct.pack_into("<II", data, 0x98 + 112 + 9 * 8, 0, 0)
        struct.pack_into("<I", data, 0x600 + 0x200, 0xc0000005)
        struct.pack_into("<I", data, 0x600 + 0x218, 1)
        struct.pack_into("<I", data, 0x600 + 0x530, 0x100003)
    return bytes(data)


def make_disable_thread_calls_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for index in range(3):
            emit("31 c9")
            call("SetLastError")
            relative("48 8b 0d", 0x2200 + index * 8)
            call("DisableThreadLibraryCalls")
            relative("89 05", 0x2340 + index * 8)
            call("GetLastError")
            relative("89 05", 0x2344 + index * 8)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"", entry)


def make_joined_worker_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        call("TlsAlloc")
        relative("89 05", 0x2200)
        emit("89 c1 ba 22 11 00 00")
        call("TlsSetValue")
        call("GetCurrentThreadId")
        relative("89 05", 0x2208)
        relative("48 8d 0d", 0x1300)
        call("SetUnhandledExceptionFilter")
        for target, result in ((0x2000, 0x2260), (0x1200, 0x2210)):
            relative("48 8d 0d", target)
            relative("48 8d 15", 0x2200)
            emit("41 b8 01 00 00 00")
            call("RunGuestWorker")
            relative("48 89 05", result)
        relative("8b 0d", 0x2200)
        call("TlsGetValue")
        relative("48 89 05", 0x2218)
        emit("31 c0 48 83 c4 28 c3")

    def worker(emit, relative, call):
        emit("48 83 ec 28")
        relative("48 89 0d", 0x2238)
        call("GetCurrentThreadId")
        relative("89 05", 0x220c)
        relative("8b 0d", 0x2200)
        call("TlsGetValue")
        relative("48 89 05", 0x2220)
        relative("8b 0d", 0x2200)
        emit("ba 33 22 00 00")
        call("TlsSetValue")
        relative("8b 0d", 0x2200)
        call("TlsGetValue")
        relative("48 89 05", 0x2228)
        relative("48 8d 0d", 0x23a0)
        call("UnhandledExceptionFilter")
        relative("89 05", 0x2240)
        relative("8b 0d", 0x2200)
        call("TlsFree")
        call("TlsAlloc")
        relative("89 05", 0x2230)
        emit("b8 78 56 00 00 48 83 c4 28 c3")

    def exception_filter(emit, relative, call):
        emit("48 8b 09 8b 01")
        relative("89 05", 0x2248)
        emit("b8 01 00 00 00 c3")

    return _make_extended_fixture(imports, b"", entry, text_size=0x400, data_size=0xe00,
                                  extra_entries=((0x1200, worker), (0x1300, exception_filter)))


def make_fls_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        relative("48 8d 0d", 0x2300)  # Non-executable destructor must be rejected.
        call("FlsAlloc")
        relative("89 05", 0x2300)
        relative("48 8d 0d", 0x1200)
        call("FlsAlloc")
        relative("89 05", 0x2304)
        emit("89 c1")
        call("FlsGetValue")
        relative("48 89 05", 0x2310)
        relative("8b 0d", 0x2304)
        emit("ba 34 12 00 00")
        call("FlsSetValue")
        relative("89 05", 0x2318)
        relative("8b 0d", 0x2304)
        call("FlsGetValue")
        relative("48 89 05", 0x2320)
        relative("8b 0d", 0x2304)
        call("FlsFree")
        relative("89 05", 0x2328)
        relative("8b 0d", 0x2304)
        call("FlsFree")
        relative("89 05", 0x232c)
        relative("48 8d 0d", 0x1200)
        call("FlsAlloc")
        relative("89 05", 0x2330)
        emit("89 c1 ba 78 56 00 00")
        call("FlsSetValue")  # Destructor runs at process-scope cleanup.
        relative("89 05", 0x2334)
        emit("31 c0 48 83 c4 28 c3")
    data = bytearray(_make_extended_fixture(imports, b"", entry, text_size=0x400))
    handler = (bytes.fromhex("48 01 0d") + struct.pack("<i", 0x2340 - 0x1207)
               + bytes.fromhex("ff 05") + struct.pack("<i", 0x2348 - 0x120d) + b"\xc3")
    data[0x400:0x400 + len(handler)] = handler
    return bytes(data)


def make_process_exit_fixture(imports, *, explicit_cleanup=False):
    def entry(emit, relative, call):
        emit("48 83 ec 28 b9 25 00 00 00")
        call("_set_errno")
        call("_errno")
        emit("8b 00")
        relative("89 05", 0x2344)
        for handler, result in ((0x1200, 0x2348), (0x1220, 0x234c), (0x2000, 0x2350)):
            relative("48 8d 0d", handler)
            call("_crt_atexit")
            relative("89 05", result)
        if explicit_cleanup:
            for output in (0x2354, 0x2358):
                call("_cexit")
                relative("8b 05", 0x2340)
                relative("89 05", output)
            call("_errno")
            emit("8b 00")
            relative("89 05", 0x2360)
            relative("48 8d 0d", 0x1200)
            call("_crt_atexit")
            relative("89 05", 0x235c)
        emit("31 c0 48 83 c4 28 c3")

    data = bytearray(_make_extended_fixture(imports, bytes(32), entry, text_size=0x400))
    for rva, digit in ((0x1200, 1), (0x1220, 2)):
        # Append the digit to the guest record.
        insn = bytes.fromhex("8b 05") + struct.pack("<i", 0x2340 - (rva + 6))
        insn += bytes((0x6b, 0xc0, 10, 0x83, 0xc0, digit))
        insn += bytes.fromhex("89 05") + struct.pack("<i", 0x2340 - (rva + 18)) + b"\xc3"
        offset = 0x200 + rva - 0x1000
        data[offset:offset + len(insn)] = insn
    return bytes(data)


def make_application_cexit_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        relative("48 8d 0d", 0x1280)
        call("_crt_atexit")
        relative("89 05", 0x2200)
        relative("48 8d 0d", 0x1200)
        emit("31 d2 45 31 c0")
        call("RunGuestWorker")
        emit("48 ba 00 00 00 00 01 00 00 00 48 31 d0 48 89 c2 48 c1 ea 20 09 d0")
        relative("09 05", 0x2200)
        call("_cexit")
        call("_cexit")
        relative("8b 05", 0x2208)
        emit("83 e8 15")
        relative("0b 05", 0x2200)
        emit("48 83 c4 28 c3")

    def worker(emit, relative, call):
        emit("48 83 ec 28")
        relative("48 8d 0d", 0x12a0)
        call("_crt_atexit")
        emit("48 83 c4 28 c3")

    def callback(digit):
        def run(emit, relative, _call):
            relative("8b 05", 0x2208)
            emit(f"6b c0 0a 83 c0 {digit:02x}")
            relative("89 05", 0x2208)
            emit("c3")
        return run

    data = bytearray(_make_extended_fixture(imports, b"", entry, text_size=0x400,
                                            extra_entries=((0x1200, worker), (0x1280, callback(1)),
                                                           (0x12a0, callback(2)))))
    struct.pack_into("<II", data, 0x98 + 112 + 9 * 8, 0, 0)
    return bytes(data)


def make_module_unwind_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for source, indirect, result in (
            (0x1040, False, 0x2340), (0x2320, True, 0x2350), (0x2328, True, 0x2360),
        ):
            relative("48 8b 0d" if indirect else "48 8d 0d", source)
            relative("48 8d 15", result + 8)
            call("RtlPcToFileHeader")
            relative("48 89 05", result)
        emit("48 83 c4 28 31 c0 c3")

    return _make_extended_fixture(imports, b"", entry)


def make_virtual_unwind_fixture(unwind, capture=None, *, context_slots=False, check_result=False):
    def entry(emit, relative, call):
        if capture:
            emit("48 83 ec 28")
            relative("e8", 0x1140)
            emit("48 83 c4 28 c3")
            emit("cc " * (0x1140 - 0x1040 - 14))
        if capture:
            emit("53 48 83 ec 60 0f 29 74 24 40")
        else:
            emit("48 83 ec 48")
        emit("b9 61 1e 00 00")
        call("SetLastError")
        if capture:
            relative("48 8d 0d", 0x2500)
            call(capture[1])
        emit("b9 01 00 00 00")
        relative("48 8d 15", 0)
        relative("4c 8b 05" if capture else "4c 8d 05", 0x2500 + 248 if capture else 0x114b)
        relative("4c 8d 0d", 0x3000)
        for offset, output in ((0x20, 0x2500), (0x28, 0x2300), (0x30, 0x2308)):
            relative("48 8d 05", output)
            emit(f"48 89 44 24 {offset:02x}")
        if context_slots:
            relative("48 8b 05", 0x2320)
            emit("48 89 44 24 38")
        else:
            emit("48 c7 44 24 38 00 00 00 00")
        call(unwind[1])
        relative("48 89 05", 0x2310)
        call("GetLastError")
        relative("89 05", 0x2318)
        if check_result:
            relative("48 8d 15", 0x1300)
            relative("48 33 15", 0x2310)
            relative("48 8d 0d", 0x1049)
            relative("48 33 0d", 0x2500 + 248)
            emit("48 09 ca 0f 95 c0 0f b6 c0")
        else:
            emit("31 c0")
        emit("0f 28 74 24 40 48 83 c4 60 5b c3" if capture else "48 83 c4 48 c3")

    error_api = "api-ms-win-core-errorhandling-l1-1-0.dll"
    errors = ((error_api, "GetLastError"), (error_api, "SetLastError"))
    imports = (unwind, *errors, capture) if capture else (unwind, *errors)
    data = bytearray(_make_extended_fixture(imports, bytes(40), entry, text_size=0x400 if capture else 0x200,
                                            data_size=0xc00 if context_slots else 0xa00))
    struct.pack_into("<II", data, 0x98 + 112 + 3 * 8, 0x3000, 12)
    pos = len(data) - 0x200
    if capture:
        handler, end = 0x1300, 0x1240
        unwind_info = bytes((0x19, 10, 4, 0, 10, 0x68, 4, 0, 5, 0xb2, 1, 0x30))
    else:
        code = bytes.fromhex("53 48 83 ec 20 0f 29 74 24 10 90 90 0f 28 74 24 10 48 83 c4 20 5b c3")
        data[0x340:0x340 + len(code)] = code
        handler, end = 0x1180, 0x1140 + len(code)
        unwind_info = bytes((0x19, 10, 4, 0, 10, 0x68, 1, 0, 5, 0x32, 1, 0x30))
    at = 0x200 + handler - 0x1000
    data[at:at + 6] = bytes.fromhex("b8 01 00 00 00 c3")
    struct.pack_into("<III", data, pos, 0x1140, end, 0x3010)
    unwind_end = pos + 0x10 + len(unwind_info)
    data[pos + 0x10:unwind_end] = unwind_info
    struct.pack_into("<II", data, unwind_end, handler, 0x52494b4f)
    if check_result:
        struct.pack_into("<II", data, 0x98 + 112 + 9 * 8, 0, 0)
    return bytes(data)


def make_capture_fixture(capture):
    def entry(emit, relative, call):
        emit("48 81 ec 28 05 00 00")  # Win64 shadow space and aligned CONTEXT
        relative("48 89 25", 0x2380)  # Expected caller RSP
        emit("48 8d 4c 24 20")  # RCX = CONTEXT
        emit("48 b8 1a 2b 3c 4d 5e 6f 70 81 66 48 0f 6e d0")  # RAX and XMM2
        emit("49 ba f1 e2 d3 c4 b5 a6 97 88 f9")  # R10 and carry
        call(capture[1])
        emit("48 8d 05 f9 ff ff ff")  # Expected return RIP
        relative("48 89 05", 0x2388)
        for index, offset in enumerate((48, 68, 120, 128, 152, 200, 248, 448, 456)):
            emit("48 8b 84 24 " + struct.pack("<I", 0x20 + offset).hex(" "))
            relative("48 89 05", 0x2390 + index * 8)
        emit("31 c0 48 81 c4 28 05 00 00 c3")
    return _make_extended_fixture((capture,), b"", entry)


def make_language_handler_fixture():
    def entry(emit, relative, call):
        emit("31 c0 c3")

    data = bytearray(_make_extended_fixture((), bytes(32), entry))
    struct.pack_into("<II", data, 0x98 + 112 + 3 * 8, 0x3000, 12)
    pos = len(data) - 0x200
    struct.pack_into("<III", data, pos, 0x1040, 0x1060, 0x300c)
    data[pos + 12:pos + 16] = bytes((0x19, 0, 0, 0))
    struct.pack_into("<II", data, pos + 16, 0x1080, 0x52494b4f)
    # Handler writes EXCEPTION_RECORD flags, establisher frame, Context.Rip,
    # and the first DWORD of DispatcherContext.HandlerData to guest storage.
    handler = bytearray()
    for opcode, rva in (
        ("8b 41 04 89 05", 0x2340), ("48 89 15", 0x2348),
        ("49 8b 80 f8 00 00 00 48 89 05", 0x2350), ("49 8b 41 38 8b 00 89 05", 0x2358),
        ("8b 41 18 89 05", 0x235c), ("48 8b 41 20 48 89 05", 0x2360), ("8b 01 89 05", 0x2368),
        ("48 8b 41 10 48 89 05", 0x2370),
        ("49 8b 41 28 48 8b 80 f8 00 00 00 48 89 05", 0x2378),
        ("49 8b 80 90 00 00 00 48 89 05", 0x2380),
        ("41 8b 40 44 89 05", 0x2388),
        ("49 8b 41 20 48 89 05", 0x2390),
    ):
        handler.extend(bytes.fromhex(opcode))
        handler.extend(struct.pack("<i", rva - (0x1080 + len(handler) + 4)))
    handler.extend(bytes.fromhex("b8 01 00 00 00 c3"))
    data[0x280:0x280 + len(handler)] = handler
    data[0x320:0x323] = bytes.fromhex("31 c0 c3")  # Separate continuation disposition.
    return bytes(data)


def _unwind_entry(emit, relative, call):
    def lookup(pc, output, result):
        relative("48 8d 0d", pc)
        relative("48 8d 15", output)
        emit("45 31 c0")
        call("RtlLookupFunctionEntry")
        relative("48 89 05", result)

    emit("48 83 ec 28")
    lookup(0x1004, 0x2340, 0x2348)
    lookup(0x1044, 0x2350, 0x2358)
    lookup(0x100a, 0x2360, 0x2368)  # End address is exclusive.
    lookup(0x1044, 0x3000, 0x2370)  # Output cannot be in the read-only table.
    emit("31 c0 48 83 c4 28 c3")


def make_export_library(*, forwarder=None):
    data = bytearray(make_fixture())
    flags, = struct.unpack_from("<H", data, 0x96)
    struct.pack_into("<H", data, 0x96, flags | 0x2000)
    struct.pack_into("<I", data, 0x98 + 16, 0)  # DLL without DllMain.
    struct.pack_into("<II", data, 0x98 + 112, 0x2180, 0x80)
    struct.pack_into("<II", data, 0x98 + 120, 0, 0)
    # One named export, one ordinal-only export, and a hole.
    data[0x580:0x600] = bytes(0x80)
    struct.pack_into("<IIHHIIIIIII", data, 0x580, 0, 0, 0, 0, 0x21c0,
                     17, 3, 1, 0x21a8, 0x21b4, 0x21b8)
    struct.pack_into("<4IH", data, 0x5a8, 0x21d8 if forwarder else 0x1060,
                     0, 0x1060, 0x21d0, 0)
    data[0x5c0:0x5cc] = b"fixture.dll\0"
    data[0x5d0:0x5d5] = b"Hash\0"
    if forwarder:
        encoded = forwarder.encode("ascii") + b"\0"
        if len(encoded) > 0x28:
            raise ValueError("Fixture forwarder is too long")
        data[0x5d8:0x5d8 + len(encoded)] = encoded
    data[0x260:0x266] = bytes.fromhex("b8 11 47 00 00 c3")
    return bytes(data)


def make_module_filename_fixture(imports):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        relative("48 8d 0d", 0x3000)
        call("GetModuleHandleW")
        relative("48 89 05", 0x23a0)
        for index, (wide, module, output, capacity) in enumerate((
            (False, 0, 0x2200, 32),
            (True, None, 0x2240, 32),
            (True, None, 0x2280, 4),
            (False, 1, 0x2290, 8),
            (True, 0, 0x3000, 32),
            (False, 0, 0x22a0, 0),
        )):
            if module is None:
                relative("48 8b 0d", 0x23a0)
            else:
                emit("b9 " + struct.pack("<I", module).hex(" "))
            relative("48 8d 15", output)
            emit("41 b8 " + struct.pack("<I", capacity).hex(" "))
            call("GetModuleFileNameW" if wide else "GetModuleFileNameA")
            relative("89 05", 0x2340 + 8 * index)
            call("GetLastError")
            relative("89 05", 0x2344 + 8 * index)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, "fixture.dll\0".encode("utf-16-le"), entry)


def make_module_lookup_fixture(imports):
    wide = b"F\0i\0x\0T\0u\0r\0E\0\0\0"
    names = wide.ljust(0x20, b"\0") + b"Hash\0Absent\0"
    return _make_extended_fixture(imports, names, _module_entry)


def _module_entry(emit, relative, call):
    emit("48 83 ec 28 31 c9")
    call("GetModuleHandleA")
    relative("48 89 05", 0x2340)
    relative("48 8d 0d", 0x3000)
    call("GetModuleHandleW")
    relative("48 89 05", 0x2348)

    relative("48 8b 0d", 0x2348)
    relative("48 8d 15", 0x3020)
    call("GetProcAddress")
    relative("48 89 05", 0x2350)
    relative("48 8b 0d", 0x2348)
    emit("ba 13 00 00 00")
    call("GetProcAddress")
    relative("48 89 05", 0x2358)
    relative("48 8b 0d", 0x2348)
    relative("48 8d 15", 0x3025)
    call("GetProcAddress")
    relative("48 89 05", 0x2360)
    relative("48 8b 05", 0x2350)
    emit("48 85 c0 75 05 48 83 c4 28 c3 ff d0 48 83 c4 28 c3")


def make_math_fixture(imports, operands):
    literals = bytearray()
    for value, sign, single in operands:
        fmt = "<f4xf4x" if single else "<dd"
        literals.extend(struct.pack(fmt, value, sign))

    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for index, ((_, symbol), (_, _, single)) in enumerate(zip(imports, operands)):
            operand = 0x3000 + index * 16
            prefix = "f3" if single else "f2"
            relative(prefix + " 0f 10 05", operand)
            relative(prefix + " 0f 10 0d", operand + 8)
            call(symbol)
            relative(prefix + " 0f 11 05", 0x2340 + index * 8)
        call("_errno")
        emit("8b 00 48 83 c4 28 c3")

    return _make_extended_fixture(imports, bytes(literals), entry, text_size=0x400)


def make_initialized_library(*, depends=False, fail=False, dynamic=False):
    data = bytearray(make_export_library())
    struct.pack_into("<I", data, 0x98 + 16, 0x1080)
    if depends:
        struct.pack_into("<II", data, 0x98 + 120, 0x2140, 40)
        struct.pack_into("<IIIII", data, 0x540, 0x2090, 0, 0, 0x20a0, 0x2080)
        data[0x554:0x568] = bytes(20)

    # This export returns the DLL's attach marker, zero before DllMain.
    data[0x260:0x267] = b"\x8b\x05" + struct.pack("<i", 0x2010 - 0x1066) + b"\xc3"
    body = bytearray.fromhex("83 fa 01 75 00")  # Non-attach branch.
    checks = []

    def must_succeed(test):
        body.extend(bytes.fromhex(test))
        body.extend(b"\x75\x00")
        checks.append(len(body) - 1)

    must_succeed("83 b9 00 20 00 00 2d")  # TLS must have run first.
    body.extend(bytes.fromhex("4d 85 c0 75 00" if dynamic else "4d 85 c0 74 00"))
    checks.append(len(body) - 1)  # The reserved argument distinguishes dynamic and static loads.
    if depends:
        body.extend(bytes.fromhex("48 83 ec 38 48 89 4c 24 20 ff 15"))
        body.extend(struct.pack("<i", 0x2080 - (0x1080 + len(body) + 4)))
        body.extend(bytes.fromhex("48 8b 4c 24 20 48 83 c4 38"))
        must_succeed("3d 11 47 00 00")
    if dynamic:
        body.extend(bytes.fromhex("ff 81 18 20 00 00"))  # Count successful or deliberately failed attach calls.
    body.extend(bytes.fromhex("c7 81 10 20 00 00 11 47 00 00 b8"))
    body.extend(struct.pack("<I", not fail))
    body.extend(b"\xc3")
    for jump in checks:
        body[jump] = len(body) - (jump + 1)
    body.extend(bytes.fromhex("31 c0 c3"))  # Failure return.
    body[4] = len(body) - 5
    body.extend(bytes.fromhex("c7 81 14 20 00 00 01 00 00 00"))
    if dynamic:
        body.extend(bytes.fromhex("ff 81 1c 20 00 00 4d 85 c0 0f 95 81 24 20 00 00"))
    body.extend(bytes.fromhex("31 c0 c3"))
    data[0x280:0x280 + len(body)] = body
    return bytes(data)


def make_thread_notification_library(*, static_tls):
    data = bytearray(make_initialized_library(dynamic=True))
    if not static_tls:
        struct.pack_into("<II", data, 0x98 + 112 + 9 * 8, 0, 0)
    # Increment one counter per reason. This DLL accesses only its own data.
    callback = bytes.fromhex("ff 84 91 10 20 00 00 b8 01 00 00 00 c3")
    data[0x280:0x280 + len(callback)] = callback
    return bytes(data)


def make_notification_client(disable, worker, module_handle):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for phase in range(2):
            if phase:
                relative("48 8d 0d", 0x3000)
                call(module_handle[1])
                emit("48 89 c1")
                call(disable[1])
                emit("83 e8 01")
                relative("09 05", 0x2200)
            relative("48 8d 0d", 0x1200)
            emit("31 d2 41 b8 01 00 00 00")
            call(worker[1])
            emit("48 c1 e8 20 83 e8 01")
            relative("09 05", 0x2200)
            call("Hash")
            emit("83 e8 02")
            relative("09 05", 0x2200)
        relative("8b 05", 0x2200)
        emit("48 83 c4 28 c3")

    def worker_entry(emit, _relative, _call):
        emit("31 c0 c3")

    imports = (disable, worker, module_handle, ("fixture.dll", "Hash"))
    data = bytearray(_make_extended_fixture(imports, b"fixture.dll\0", entry, text_size=0x400,
                                            extra_entries=((0x1200, worker_entry),)))
    struct.pack_into("<II", data, 0x98 + 112 + 9 * 8, 0, 0)
    return bytes(data)


def make_tls_worker_client(worker):
    def tls_address(emit, relative):
        emit("65 48 8b 04 25 58 00 00 00")
        relative("8b 0d", 0x2020)
        emit("48 8b 04 c8")

    def entry(emit, relative, call):
        emit("48 83 ec 28")
        tls_address(emit, relative)
        emit("c7 00 6d 61 69 6e")  # "main", isolated from both workers.
        for _ in range(2):
            relative("48 8d 0d", 0x1200)
            emit("31 d2 41 b8 01 00 00 00")
            call(worker[1])
            emit("48 ba 00 00 00 00 01 00 00 00 48 31 d0 48 89 c2 48 c1 ea 20 09 d0")
            relative("09 05", 0x2200)
        tls_address(emit, relative)
        emit("8b 00 35 6d 61 69 6e")
        relative("0b 05", 0x2200)
        emit("48 83 c4 28 c3")

    def worker_entry(emit, relative, call):
        emit("48 83 ec 28")
        tls_address(emit, relative)
        emit("8b 10 c7 00 00 00 00 00 81 f2 73 65 65 64 89 54 24 20")  # "seed"
        call("Hash")
        emit("35 64 6c 6c 21 0b 44 24 20 48 83 c4 28 c3")  # "dll!"

    return _make_extended_fixture((worker, ("fixture.dll", "Hash")), b"", entry, text_size=0x400,
                                  extra_entries=((0x1200, worker_entry),))


def make_tls_worker_library():
    data = bytearray(make_thread_notification_library(static_tls=True))
    data[0x440:0x444] = b"dll!"
    export = bytes.fromhex("65 48 8b 04 25 58 00 00 00 8b 0d")
    export += struct.pack("<i", 0x2020 - (0x1060 + len(export) + 4))
    export += bytes.fromhex("48 8b 04 c8 8b 10 c7 00 00 00 00 00 89 d0 c3")
    data[0x260:0x260 + len(export)] = export
    return bytes(data)


def make_dynamic_library_fixture(imports):
    payload = bytearray(0x70)
    for offset, name in ((0, "fixture.dll"), (0x30, "failed.dll")):
        encoded = (name + "\0").encode("utf-16-le")
        payload[offset:offset + len(encoded)] = encoded
    payload[0x50:0x5c] = b"fixture.dll\0"
    payload[0x60:0x65] = b"Hash\0"

    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for index, (name, argument, second) in enumerate((
            ("GetModuleHandleW", 0x3000, None),
            ("LoadLibraryW", 0x3000, None),
            ("LoadLibraryExA", 0x3050, 0),
            ("FreeLibrary", None, None),
            ("GetProcAddress", None, 0x3060),
            ("FreeLibrary", None, None),
            ("GetModuleHandleW", 0x3000, None),
            ("FreeLibrary", None, None),
            ("LoadLibraryExW", 0x3030, 0),
            ("LoadLibraryA", 0x3050, None),
            ("LoadLibraryExA", 0x3050, 2),
        )):
            if argument is None:
                relative("48 8b 0d", 0x2348)
            else:
                relative("48 8d 0d", argument)
            if name.startswith("LoadLibraryEx"):
                emit("31 d2 41 b8 " + struct.pack("<I", second).hex(" "))
            elif second is not None:
                relative("48 8d 15", second)
            call(name)
            if name == "FreeLibrary":
                emit("89 c0")
            relative("48 89 05", 0x2340 + 8 * index)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, payload, entry)


def make_process_fixture(imports):
    return _make_extended_fixture(imports, b"", _process_entry)


def _process_entry(emit, relative, call):
    emit("48 83 ec 28")
    call("GetCommandLineA")
    relative("48 89 05", 0x2378)
    emit("48 8b 00")
    relative("48 89 05", 0x2340)
    emit("b9 01 00 00 00")
    call("_configure_narrow_argv")
    relative("89 05", 0x2348)
    call("__p___argc")
    emit("8b 00")
    relative("89 05", 0x234c)
    call("__p___argv")
    emit("48 8b 00 48 8b 50 10")  # Dereference argv and read its terminator.
    relative("48 89 15", 0x2350)
    emit("48 8b 40 08 48 8b 00")  # Read the second argument.
    relative("48 89 05", 0x2358)
    call("_initialize_narrow_environment")
    relative("89 05", 0x2360)
    call("_get_initial_narrow_environment")
    emit("48 8b 00 48 8b 00")
    relative("48 89 05", 0x2368)
    emit("b9 02 00 00 00")
    call("_configure_narrow_argv")  # Wildcard expansion is not implemented.
    relative("89 05", 0x2370)
    relative("48 8d 0d", 0x2374)
    call("_get_errno")
    relative("89 05", 0x2380)
    call("_get_narrow_winmain_command_line")
    relative("48 2b 05", 0x2378)  # Return the pointer offset within the guest command line.
    relative("48 89 05", 0x2378)
    relative("8b 05", 0x2380)
    emit("48 83 c4 28 c3")


def make_ctype_fixture(imports, calls):
    def entry(emit, relative, call):
        emit("48 83 ec 28")
        for index, (name, value) in enumerate(calls):
            emit("b9")
            emit(struct.pack("<i", value).hex())
            call(name)
            relative("89 05", 0x2340 + index * 4)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"", entry)


def make_critical_section_fixture(imports):
    def entry(emit, relative, call):
        def lock_call(name):
            relative("48 8d 0d", 0x2300)
            call(name)

        emit("48 83 ec 28")
        lock_call("InitializeCriticalSection")
        lock_call("EnterCriticalSection")
        lock_call("TryEnterCriticalSection")
        relative("89 05", 0x2340)
        lock_call("LeaveCriticalSection")
        lock_call("LeaveCriticalSection")
        lock_call("DeleteCriticalSection")
        lock_call("TryEnterCriticalSection")
        relative("89 05", 0x2344)
        call("GetLastError")
        relative("89 05", 0x2348)
        emit("ba 10 00 00 00 41 b8 00 00 00 01")
        lock_call("InitializeCriticalSectionEx")
        relative("89 05", 0x234c)
        lock_call("DeleteCriticalSection")
        emit("ba 40 00 00 00")
        lock_call("InitializeCriticalSectionAndSpinCount")
        relative("89 05", 0x2350)
        lock_call("DeleteCriticalSection")
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"", entry)


def make_condition_fixture(imports):
    def entry(emit, relative, call):
        def section(name):
            relative("48 8d 0d", 0x2300)
            call(name)

        def condition(name):
            relative("48 8d 0d", 0x2330)
            call(name)

        emit("48 83 ec 28")
        section("InitializeCriticalSection")
        condition("InitializeConditionVariable")
        section("EnterCriticalSection")
        relative("48 8d 0d", 0x2330)
        relative("48 8d 15", 0x2300)
        emit("45 31 c0")
        call("SleepConditionVariableCS")
        relative("89 05", 0x2340)
        call("GetLastError")
        relative("89 05", 0x2344)
        section("LeaveCriticalSection")  # Must be the owner again.
        section("DeleteCriticalSection")  # No lingering sleeper may block delete.
        section("TryEnterCriticalSection")
        relative("89 05", 0x2348)
        call("GetLastError")
        relative("89 05", 0x234c)
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"", entry)


def make_srw_fixture(imports):
    def entry(emit, relative, call):
        def lock(name, result=None):
            relative("48 8d 0d", 0x2300)
            call(name)
            if result is not None:
                emit("0f b6 c0")  # TryAcquire returns a Win32 BOOLEAN.
                relative("89 05", result)

        def timed_wait(flags, result):
            relative("48 8d 0d", 0x2330)
            relative("48 8d 15", 0x2300)
            emit("45 31 c0")  # Zero timeout.
            emit(f"41 b9 {flags:02x} 00 00 00")
            call("SleepConditionVariableSRW")
            relative("89 05", result)
            call("GetLastError")
            relative("89 05", result + 4)

        emit("48 83 ec 28")
        lock("AcquireSRWLockExclusive")  # Static SRWLOCK_INIT.
        lock("TryAcquireSRWLockShared", 0x2340)
        timed_wait(0, 0x2344)
        lock("ReleaseSRWLockExclusive")
        lock("InitializeSRWLock")
        lock("AcquireSRWLockShared")
        lock("TryAcquireSRWLockExclusive", 0x234c)
        timed_wait(1, 0x2350)
        lock("ReleaseSRWLockShared")
        lock("TryAcquireSRWLockExclusive", 0x2358)
        lock("ReleaseSRWLockExclusive")
        lock("TryAcquireSRWLockShared", 0x235c)
        lock("ReleaseSRWLockShared")
        emit("31 c0 48 83 c4 28 c3")

    return _make_extended_fixture(imports, b"", entry, text_size=0x400)


def make_process_library(imports):
    def dll_entry(emit, relative, call):
        emit("83 fa 01 74 03 31 c0 c3")  # Ignore detach.
        emit("48 83 ec 28 b9 01 00 00 00")
        call("_configure_narrow_argv")
        emit("85 c0 74 07 31 c0 48 83 c4 28 c3")
        call("__p___argc")
        emit("83 38 02 0f 94 c0 0f b6 c0 48 83 c4 28 c3")

    data = bytearray(_make_extended_fixture(imports, b"", dll_entry))
    flags, = struct.unpack_from("<H", data, 0x96)
    struct.pack_into("<H", data, 0x96, flags | 0x2000)
    return bytes(data)
