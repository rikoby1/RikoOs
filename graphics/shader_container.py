"""Strict extraction of a known Xbox native shader container layout.

The outer DXContainer is documented by LLVM. Console field positions are
interoperability observations described in the local XCL research reference.
"""
from dataclasses import dataclass
import struct

from runtime.stream import StreamError, inflate_exact

MAX_CONTAINER = 16 * 1024 * 1024
MAX_STAGE = 4 * 1024 * 1024


class ShaderFormatError(ValueError):
    pass


@dataclass(frozen=True)
class NativeStage:
    code: bytes
    wave_size: int
    shader_kind: int


def checked_ranges(ranges, floor, ceiling):
    previous = floor
    for begin, end in sorted(ranges):
        if begin < previous or begin >= end or end > ceiling:
            raise ShaderFormatError("Overlapping or out-of-bounds shader records")
        previous = end


def container_parts(data):
    """Validate a DXContainer and return its part payloads as bounded views."""
    view = memoryview(data)
    if not 32 <= len(view) <= MAX_CONTAINER or view[:4] != b"DXBC":
        raise ShaderFormatError("Expected a bounded DXContainer")
    major, minor, size, count = struct.unpack_from("<HHII", view, 20)
    table_end = 32 + count * 4
    if (major, minor) != (1, 0) or size != len(view) or not 1 <= count <= 128 or table_end > size:
        raise ShaderFormatError("Invalid DXContainer header")
    spans, parts = [], []
    for (offset,) in struct.iter_unpack("<I", view[32:table_end]):
        if offset < table_end or offset > size - 8:
            raise ShaderFormatError("Invalid DXContainer part offset")
        kind, length = struct.unpack_from("<4sI", view, offset)
        end = offset + 8 + length
        spans.append((offset, end))
        parts.append((kind, view[offset + 8:end]))
    checked_ranges(spans, table_end, size)
    return tuple(parts)


def extract_native_stages(data):
    """Return statically bounded RDNA2 variants from a DXBC/XDAT container."""
    programs = [part for name, part in container_parts(data) if name == b"DXIL"]
    if len(programs) != 1:
        raise ShaderFormatError("Expected one DXIL program record")
    return _native_program(programs[0])


def _native_program(program):
    if len(program) < 36 or program[8:12] != b"DXIL" or program[24:28] != b"XDAT":
        raise ShaderFormatError("Unsupported DXIL program layout")
    shader_kind, size_words = struct.unpack_from("<HI", program, 2)
    placeholder, placeholder_size = struct.unpack_from("<II", program, 16)
    placeholder += 8
    if (size_words * 4 != len(program) or placeholder_size != 4 or placeholder < 36
            or program[placeholder:placeholder + 4] != b"NOBC"):
        raise ShaderFormatError("Missing native DXIL placeholder")
    count, table = struct.unpack_from("<II", program, 28)
    table_end = table + count * 12
    if not 1 <= count <= 64 or table < 36 or table_end > placeholder:
        raise ShaderFormatError("Invalid XDAT table")
    entries = tuple(struct.iter_unpack("<III", program[table:table_end]))
    checked_ranges(((offset, offset + size) for _, offset, size in entries), table_end, len(program))
    for kind, offset, size in entries:
        end = offset + size
        if offset < placeholder + 4 and end > placeholder:
            if kind != 0x07 or offset > placeholder or end < placeholder + 4:
                raise ShaderFormatError("XDAT record overlaps the native placeholder")
    stages = tuple(_decompress_stage(program[offset:offset + size], shader_kind)
                   for kind, offset, size in entries if kind == 0x0d)
    if not stages:
        raise ShaderFormatError("No native XBCH variant")
    return stages


def _decompress_stage(record, shader_kind):
    if len(record) < 24 or record[:4] != b"XBCH":
        raise ShaderFormatError("Invalid XBCH stage")
    version, compressed_size, _, raw_size = struct.unpack_from("<IIII", record, 4)
    if version != 3 or compressed_size != len(record) - 24 or not 0xd8 <= raw_size <= MAX_STAGE:
        raise ShaderFormatError("Unsupported XBCH size or version")
    try:
        raw = inflate_exact(record[24:], raw_size)
    except StreamError as exc:
        raise ShaderFormatError(str(exc)) from exc
    magic, version, length = struct.unpack_from("<4sII", raw)
    if magic != b"FSSM" or version != 0x101 or length != raw_size - 16:
        raise ShaderFormatError("Invalid FSSM header")
    code_rva, code_size = struct.unpack_from("<QQ", raw, 0xc0)
    code_offset = code_rva + 16
    flags, = struct.unpack_from("<I", raw, 0xd4)
    if code_offset < 0xd8 or code_offset % 4 or not code_size or code_size % 4 or code_offset + code_size > raw_size:
        raise ShaderFormatError("Invalid FSSM code span")
    return NativeStage(raw[code_offset:code_offset + code_size], 32 if flags & 32 else 64, shader_kind)
