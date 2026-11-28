"""Validated D3D12 descriptor-table layout for bounded root signatures."""
from dataclasses import dataclass
import struct

from .shader_container import ShaderFormatError, checked_ranges, container_parts

APPEND = 0xffffffff
MAX_DESCRIPTORS = 4096
TYPES = ("srv", "uav", "cbv", "sampler")
STAGES = {"vertex": 1, "tess_control": 2, "tess_evaluation": 3, "geometry": 4,
          "fragment": 5, "task": 6, "mesh": 7, "compute": None}
VIEWS = {
    "srv": {"sampled_image", "uniform_texel_buffer", "storage_buffer"},
    "uav": {"storage_image", "storage_texel_buffer", "storage_buffer"},
    "cbv": {"uniform_buffer"},
    "sampler": {"sampler"},
}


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
        return self.resolve_span(kind, space, register, 1)

    def resolve_span(self, kind, space, register, count):
        if count < 1:
            raise ValueError("Descriptor array must contain at least one element")
        for item in self.ranges:
            delta = register - item.register
            if item.kind == kind and item.space == space and 0 <= delta <= item.count - count:
                return item.heap_offset + delta
        raise KeyError((kind, space, register, count))


@dataclass(frozen=True)
class RootLayout:
    version: int
    flags: int
    tables: tuple[DescriptorTable, ...]


@dataclass(frozen=True)
class ShaderResource:
    kind: str
    space: int
    register: int
    count: int
    view: str
    stage: str


@dataclass(frozen=True)
class VulkanBinding:
    set_index: int
    binding: int
    count: int
    view: str
    stages: frozenset[str]


def plan_vulkan_bindings(layout, resources):
    """Resolve declared shader resources. Bindings use heap offsets within their root table."""
    slots = {}
    occupied = {}
    for resource in resources:
        if resource.stage not in STAGES or resource.view not in VIEWS.get(resource.kind, ()):
            raise ShaderFormatError("Unsupported resource view or shader stage")
        matches = []
        visibility = STAGES[resource.stage]
        for index, table in enumerate(layout.tables):
            if table.visibility not in (0, visibility):
                continue
            try:
                offset = table.resolve_span(resource.kind, resource.space, resource.register, resource.count)
            except KeyError:
                continue
            matches.append((index, offset))
        if len(matches) != 1:
            raise ShaderFormatError("Shader resource must resolve to exactly one visible root table")
        key = matches[0]
        old = slots.get(key)
        if old is None:
            span = set(range(key[1], key[1] + resource.count))
            used = occupied.setdefault(key[0], set())
            if used & span:
                raise ShaderFormatError("Vulkan binding spans overlap")
            used.update(span)
            slots[key] = (resource, {resource.stage})
        else:
            previous, stages = old
            if (resource.kind, resource.space, resource.register, resource.count, resource.view) != (
                previous.kind, previous.space, previous.register, previous.count, previous.view
            ):
                raise ShaderFormatError("Conflicting views for one Vulkan binding")
            stages.add(resource.stage)
    return tuple(VulkanBinding(*key, resource.count, resource.view, frozenset(stages))
                 for key, (resource, stages) in sorted(slots.items()))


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
