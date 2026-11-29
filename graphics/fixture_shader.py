"""Build a small original container for tests of the XDAT extraction path."""
import struct
import zlib


def make_container(code, *, kind=0, wave_size=32):
    raw = bytearray(0x100 + len(code))
    struct.pack_into("<4sII", raw, 0, b"FSSM", 0x101, len(raw) - 16)
    struct.pack_into("<QQ", raw, 0xc0, 0xf0, len(code))
    struct.pack_into("<I", raw, 0xd4, 32 if wave_size == 32 else 0)
    raw[0x100:] = code
    payload = zlib.compress(raw)
    chunk = struct.pack("<4sIIIII", b"XBCH", 3, len(payload), 0, len(raw), 0) + payload
    nested = (60 + len(chunk) + 3) & ~3
    placeholder = nested + 24
    program = bytearray(placeholder + 4)
    struct.pack_into("<II4sIII", program, 0, 0x60 | (kind << 16), len(program) // 4, b"DXIL", 0,
                     placeholder - 8, 4)
    struct.pack_into("<4sII6I", program, 24, b"XDAT", 2, 36,
                     0x0d, 60, len(chunk), 0x07, nested, 28)
    program[60:60 + len(chunk)] = chunk
    struct.pack_into("<II4sIII", program, nested, 0x60 | (kind << 16), 7, b"DXIL", 0, 16, 4)
    program[placeholder:] = b"NOBC"
    return struct.pack("<4s16xHHIII4sI", b"DXBC", 1, 0, 44 + len(program), 1, 36,
                       b"DXIL", len(program)) + program
