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
