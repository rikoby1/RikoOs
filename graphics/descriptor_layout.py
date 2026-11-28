"""Validated D3D12 descriptor-table layout for bounded root signatures."""
from dataclasses import dataclass
import struct

from .shader_container import ShaderFormatError, checked_ranges, container_parts

APPEND = 0xffffffff
MAX_DESCRIPTORS = 4096
TYPES = ("srv", "uav", "cbv", "sampler")


@dataclass(frozen=True)
class DescriptorRange:
    kind: str
    count: int
    register: int
    space: int
    flags: int
    heap_offset: int


@dataclass(frozen=True)
class DescriptorTable:
    visibility: int
    ranges: tuple[DescriptorRange, ...]

    def resolve(self, kind, space, register):
        for item in self.ranges:
            delta = register - item.register
            if item.kind == kind and item.space == space and 0 <= delta < item.count:
                return item.heap_offset + delta
        raise KeyError((kind, space, register))


@dataclass(frozen=True)
class RootLayout:
    version: int
    flags: int
    tables: tuple[DescriptorTable, ...]


def read_descriptor_tables(blob):
    parts = [part for name, part in container_parts(blob) if name == b"RTS0"]
    if len(parts) != 1 or len(parts[0]) < 24:
        raise ShaderFormatError("Expected exactly one complete RTS0 root signature")
    data = parts[0]
    version, count, headers, static_count, _, flags = struct.unpack_from("<6I", data)
    if version not in (1, 2) or static_count or count > 64:
        raise ShaderFormatError("Unsupported root signature version, parameter count or static sampler")
    if not count:
        return RootLayout(version, flags, ())
    headers_end = headers + count * 12
    if headers < 24 or headers % 4 or headers_end > len(data):
        raise ShaderFormatError("Invalid root parameter headers")
    record_size = 20 if version == 1 else 24
    layout = []
    spans = [(headers, headers_end)]
    for kind, visibility, offset in struct.iter_unpack("<III", data[headers:headers_end]):
        if kind != 0 or visibility > 7:
            raise ShaderFormatError("Only descriptor-table root parameters are supported")
        if offset < 24 or offset % 4 or offset + 8 > len(data):
            raise ShaderFormatError("Invalid descriptor table offset")
        ranges, start = struct.unpack_from("<II", data, offset)
        end = start + ranges * record_size
        if not 1 <= ranges <= 64 or start < 24 or start % 4 or end > len(data):
            raise ShaderFormatError("Invalid descriptor range array")
        spans.extend(((offset, offset + 8), (start, end)))
        layout.append(_table(visibility, version, data[start:end]))
    checked_ranges(spans, 24, len(data))
    return RootLayout(version, flags, tuple(layout))


def _table(visibility, version, data):
    ranges, placed = [], []
    registers = {}
    cursor = 0
    fmt = "<5I" if version == 1 else "<6I"
    for kind, count, register, space, *tail in struct.iter_unpack(fmt, data):
        flags = tail[0] if version == 2 else 0
        if kind >= len(TYPES) or not 1 <= count <= MAX_DESCRIPTORS or register + count > 1 << 32:
            raise ShaderFormatError("Unsupported descriptor type or unbounded range")
        offset = cursor if tail[-1] == APPEND else tail[-1]
        cursor = offset + count
        placed.append((offset, cursor))
        resource = TYPES[kind]
        registers.setdefault((resource, space), []).append((register, register + count))
        ranges.append(DescriptorRange(resource, count, register, space, flags, offset))

    checked_ranges(placed, 0, MAX_DESCRIPTORS)
    for register_ranges in registers.values():
        checked_ranges(register_ranges, 0, 1 << 32)
    if "sampler" in {r.kind for r in ranges} and any(r.kind != "sampler" for r in ranges):
        raise ShaderFormatError("Sampler and resource descriptors require separate tables")
    return DescriptorTable(visibility, tuple(ranges))
