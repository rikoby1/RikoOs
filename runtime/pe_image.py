"""Read-only section mapping plan for a candidate Scarlett executable."""
import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import struct

IMPORT_DESCRIPTOR = struct.Struct("<IIIII")
DELAY_DESCRIPTOR = struct.Struct("<IIIIIIII")
ORDINAL_FLAG = 1 << 63
MAX_IMPORTS = 65536
DEFAULT_IMAGE_LIMIT = 256 * 1024 * 1024


@dataclass(frozen=True)
class Section:
    name: str
    rva: int
    virtual_size: int
    raw_offset: int
    raw_size: int
    flags: int


@dataclass(frozen=True)
class Import:
    dll: str
    symbol: str | None
    ordinal: int | None
    iat_rva: int


@dataclass(frozen=True)
class Export:
    rva: int | None
    forwarder: str | None = None


@dataclass(frozen=True)
class Tls:
    template_rva: int | None
    template_size: int
    zero_fill: int
    index_rva: int
    callbacks: tuple[int, ...]
    alignment: int = 16
    callback_table_rva: int | None = None


@dataclass(frozen=True)
class LoadConfig:
    size: int
    security_cookie_rva: int | None
    guard_flags: int
    guard_targets_present: bool


@dataclass(frozen=True)
class Image:
    base: int
    size: int
    entry: int
    sections: tuple[Section, ...]
    imports: tuple[Import, ...]
    delay_imports: tuple[Import, ...]
    relocations: tuple[int, ...]
    tls: Tls | None
    header_size: int = 0
    unwind_entries: int = 0
    load_config: LoadConfig | None = None
    unwind_rva: int = 0
    exports: dict[str | int, Export] | None = None


def _section_range(sections, rva, size, backed=False):
    for section in sections:
        available = min(section.virtual_size, section.raw_size) if backed else section.virtual_size
        delta = rva - section.rva
        if 0 <= delta < available and size <= available - delta:
            return section, delta, available - delta
    kind = "file-backed" if backed else "mapped"
    raise ValueError(f"PE RVA outside {kind} sections")


def _backing(sections, rva, size):
    section, delta, available = _section_range(sections, rva, size, backed=True)
    return section.raw_offset + delta, available


def _read_exports(read, sections, rva, size):
    if not rva and not size:
        return {}
    if not rva or size < 40:
        raise ValueError("Invalid PE export directory")
    offset, _ = _backing(sections, rva, size)
    fields = struct.unpack("<IIHHIIIIIII", read(offset, 40))
    base, addresses, names, eat, name_table, ordinal_table = fields[5:]
    if max(addresses, names) > MAX_IMPORTS or (addresses and base + addresses - 1 > 0xffffffff):
        raise ValueError("PE export count or ordinal range is unsupported")

    def table(address, count, layout):
        if not count:
            return ()
        entry = struct.Struct(layout)
        offset, _ = _backing(sections, address, count * entry.size)
        return tuple(value for (value,) in entry.iter_unpack(read(offset, count * entry.size)))

    def text(address, limit=4096):
        offset, available = _backing(sections, address, 1)
        value, terminator, _ = read(offset, min(limit, available, 4096)).partition(b"\0")
        if not terminator or not value or not value.isascii() or any(not 32 < ch < 127 for ch in value):
            raise ValueError("Invalid PE export string")
        return value.decode("ascii")

    exports = {}
    for index, target in enumerate(table(eat, addresses, "<I")):
        if not target:
            continue
        if rva <= target < rva + size:
            exports[base + index] = Export(None, text(target, rva + size - target))
        else:
            _section_range(sections, target, 1)
            exports[base + index] = Export(target)
    for name, index in zip(table(name_table, names, "<I"), table(ordinal_table, names, "<H")):
        target = exports.get(base + index)
        if target is None:
            raise ValueError("PE named export points to an absent ordinal")
        name = text(name)
        if name in exports:
            raise ValueError("Duplicate PE export name")
        exports[name] = target
    return exports


def _read_imports(read, sections, directory_rva, directory_size, *, delay=False):
    if not directory_rva and not directory_size:
        return ()

    def backing(rva, size):
        return _backing(sections, rva, size)

    def c_string(rva, prefix=0):
        offset, available = backing(rva, prefix + 1)
        raw = read(offset + prefix, min(available - prefix, 4096))
        value, separator, _ = raw.partition(b"\0")
        if not separator or not value or not value.isascii() or any(not 32 < c < 127 for c in value):
            raise ValueError("Invalid PE import name")
        return value.decode("ascii")

    descriptor = DELAY_DESCRIPTOR if delay else IMPORT_DESCRIPTOR
    if not directory_rva or not descriptor.size <= directory_size <= 65536:
        raise ValueError("Invalid PE import directory")
    table_offset, _ = backing(directory_rva, directory_size)
    descriptors = read(table_offset, directory_size)
    imports = []
    used_slots = set()
    for cursor in range(0, directory_size - descriptor.size + 1, descriptor.size):
        fields = descriptor.unpack_from(descriptors, cursor)
        if not any(fields):
            return tuple(imports)
        if delay:
            attributes, name, handle, iat, lookup, bound, unload, _ = fields
            if attributes != 1 or not lookup or bound or unload:
                raise ValueError("Unsupported PE delay import descriptor (requires unbound RVAs)")
            _section_range(sections, handle, 8)
        else:
            lookup, _, _, name, iat = fields
        if not name or not iat or iat % 8 or lookup % 8:
            raise ValueError("Missing or misaligned PE import fields")
        dll = c_string(name)
        if any(char in dll for char in ("/", "\\", ":")) or dll in (".", ".."):
            raise ValueError("PE import DLL must be a basename")
        table, available = backing(lookup or iat, 8)
        count = min(available // 8, MAX_IMPORTS - len(imports) + 1)
        thunks = read(table, count * 8)
        for index, (value,) in enumerate(struct.iter_unpack("<Q", thunks)):
            if value == 0:
                # Validate the terminating IAT slot as well as the lookup table.
                backing(iat + index * 8, 8)
                break
            slot = iat + index * 8
            backing(slot, 8)
            if len(imports) == MAX_IMPORTS or slot in used_slots:
                raise ValueError("Too many PE imports or duplicate IAT slot")
            used_slots.add(slot)
            if value & ORDINAL_FLAG:
                if value & ~(ORDINAL_FLAG | 0xffff):
                    raise ValueError("Invalid PE import ordinal")
                imports.append(Import(dll, None, value & 0xffff, slot))
            else:
                if value > 0xffffffff:
                    raise ValueError("Invalid PE import name RVA")
                imports.append(Import(dll, c_string(value, prefix=2), None, slot))
        else:
            raise ValueError("Missing PE import thunk terminator")
    raise ValueError("Missing PE import descriptor terminator")


def _read_relocations(read, sections, rva, size):
    if not rva and not size:
        return ()
    if not rva or not 8 <= size <= 8 * 1024 * 1024:
        raise ValueError("Invalid PE relocation directory")
    offset, _ = _backing(sections, rva, size)
    data = read(offset, size)
    cursor = 0
    targets = set()
    while cursor < size:
        if size - cursor < 8:
            raise ValueError("Truncated PE relocation block")
        page, block_size = struct.unpack_from("<II", data, cursor)
        if page % 4096 or block_size < 8 or block_size % 4 or block_size > size - cursor:
            raise ValueError("Invalid PE relocation block")
        for (fixup,) in struct.iter_unpack("<H", data[cursor + 8:cursor + block_size]):
            kind = fixup >> 12
            if kind == 0:
                continue
            if kind != 10:
                raise ValueError("Unsupported AMD64 PE relocation type")
            target = page + (fixup & 4095)
            _section_range(sections, target, 8)
            if target in targets:
                raise ValueError("Duplicate PE relocation target")
            targets.add(target)
        cursor += block_size
    ordered = tuple(sorted(targets))
    if any(b - a < 8 for a, b in zip(ordered, ordered[1:])):
        raise ValueError("Overlapping PE relocation targets")
    return ordered


def _read_tls(read, sections, base, rva, size):
    if not rva and not size:
        return None
    if not rva or size != 40:
        raise ValueError("Invalid PE TLS directory")
    offset, _ = _backing(sections, rva, size)
    start, end, index, callbacks, zero_fill, characteristics = struct.unpack("<QQQQII", read(offset, size))
    encoded_alignment = (characteristics >> 20) & 15
    if encoded_alignment == 15:
        raise ValueError("Invalid PE TLS alignment")
    alignment = 1 << (encoded_alignment - 1) if encoded_alignment else 16
    if (start or end) and not base <= start <= end:
        raise ValueError("Invalid PE TLS template range")
    template_size = end - start
    if template_size:
        _backing(sections, start - base, template_size)
    index_rva = index - base
    section, _, _ = _section_range(sections, index_rva, 4)
    if not section.flags & 0x80000000:
        raise ValueError("PE TLS index must be writable")
    callback_rvas = []
    if callbacks:
        offset, available = _backing(sections, callbacks - base, 8)
        for (va,) in struct.iter_unpack("<Q", read(offset, min(available // 8, 1024) * 8)):
            if va == 0:
                break
            callback = va - base
            section, _, _ = _section_range(sections, callback, 1, backed=True)
            if not section.flags & 0x20000000:
                raise ValueError("PE TLS callback must be executable")
            callback_rvas.append(callback)
        else:
            raise ValueError("Missing PE TLS callback terminator")
    return Tls(start - base if start else None, template_size, zero_fill, index_rva,
               tuple(callback_rvas), alignment, callbacks - base if callbacks else None)


def _read_load_config(read, sections, base, rva, size):
    if not rva and not size:
        return None
    if not rva or size < 4:
        raise ValueError("Invalid PE load configuration")
    offset, _ = _backing(sections, rva, size)
    declared, = struct.unpack("<I", read(offset, 4))
    if not 4 <= declared <= size:
        raise ValueError("Invalid PE load configuration size")
    config = read(offset, min(declared, 148))

    def field(at, layout):
        return struct.unpack_from(layout, config, at)[0] if at + struct.calcsize(layout) <= len(config) else 0

    cookie = field(88, "<Q")
    if cookie:
        section, _, _ = _section_range(sections, cookie - base, 8)
        if not section.flags & 0x80000000:
            raise ValueError("PE security cookie must be writable")
    return LoadConfig(declared, cookie - base if cookie else None, field(144, "<I"),
                      bool(field(112, "<Q") or field(120, "<Q")))


def _unwind_count(sections, rva, size):
    if not rva and not size:
        return 0
    if not rva or not size or size % 12:
        raise ValueError("Invalid AMD64 PE exception directory")
    _backing(sections, rva, size)
    return size // 12


def read_image(path: Path) -> Image:
    return _inspect_image(path, None)


def read_library(path: Path) -> Image:
    """Inspect a DLL and its exports without mapping or initializing it."""
    return _inspect_image(path, None, library=True)


def map_image(path: Path, max_image_size=DEFAULT_IMAGE_LIMIT) -> tuple[Image, bytearray]:
    """Read and map the PE through a single file handle into a non-executable buffer."""
    if type(max_image_size) is not int or max_image_size <= 0:
        raise ValueError("Expected a positive PE image limit")
    return _inspect_image(path, max_image_size)


def map_library(path: Path, max_image_size=DEFAULT_IMAGE_LIMIT) -> tuple[Image, bytearray]:
    """Map an AMD64 DLL as data, preserving the inspected exports from the same handle."""
    if type(max_image_size) is not int or max_image_size <= 0:
        raise ValueError("Expected a positive PE image limit")
    return _inspect_image(path, max_image_size, library=True)


def _inspect_image(path, max_image_size, *, library=False):
    with path.open("rb") as f:
        file_size = os.fstat(f.fileno()).st_size

        def read(offset, size):
            if offset > file_size or size > file_size - offset:
                raise ValueError("PE header exceeds file bounds")
            f.seek(offset)
            data = f.read(size)
            if len(data) != size:
                raise ValueError("Truncated PE header")
            return data

        dos = read(0, 64)
        if dos[:2] != b"MZ":
            raise ValueError("Missing DOS signature")
        pe, = struct.unpack_from("<I", dos, 0x3c)
        signature, machine, count, _, _, _, optional_size, flags = struct.unpack(
            "<4sHHIIIHH", read(pe, 24))
        if signature != b"PE\0\0" or machine != 0x8664:
            raise ValueError("Expected AMD64 PE signature")
        if not 1 <= count <= 96 or not 112 <= optional_size <= 4096 or bool(flags & 0x2000) != library or not flags & 2:
            raise ValueError("Unsupported PE section count, header size or image flags")

        optional = read(pe + 24, optional_size)
        if optional[:2] != b"\x0b\x02":
            raise ValueError("Expected PE32+ optional header")
        entry, = struct.unpack_from("<I", optional, 16)
        base, = struct.unpack_from("<Q", optional, 24)
        image_size, header_size = struct.unpack_from("<II", optional, 56)
        if max_image_size is not None and image_size > max_image_size:
            raise ValueError("PE image exceeds the mapping limit")
        directory_count, = struct.unpack_from("<I", optional, 108)
        if directory_count > (len(optional) - 112) // 8:
            raise ValueError("PE data directories exceed the optional header")
        def directory(index):
            if index >= directory_count:
                return 0, 0
            return struct.unpack_from("<II", optional, 112 + index * 8)
        table_offset = pe + 24 + optional_size
        if not table_offset + count * 40 <= header_size <= min(file_size, image_size):
            raise ValueError("PE section table extends beyond the headers")
        if base + image_size > 1 << 64:
            raise ValueError("PE virtual base and size overflow")

        sections = []
        for name, size, rva, raw_size, raw_offset, _, _, _, _, attributes in struct.iter_unpack(
            "<8sIIIIIIHHI", read(table_offset, count * 40)
        ):
            virtual_size = size or raw_size
            if virtual_size and (rva < header_size or rva + virtual_size > image_size):
                raise ValueError("PE section outside the virtual image")
            if raw_size and (raw_offset < header_size or raw_offset + raw_size > file_size):
                raise ValueError("PE section outside the backing file")
            sections.append(Section(name.rstrip(b"\0").decode("ascii", "replace"),
                                    rva, virtual_size, raw_offset, raw_size, attributes))

        previous_end = header_size
        for section in sorted(sections, key=lambda item: item.rva):
            if section.virtual_size:
                if section.rva < previous_end:
                    raise ValueError("Overlapping PE virtual sections")
                previous_end = section.rva + section.virtual_size
        if (entry or not library) and not any(s.flags & 0x20000000 and s.rva <= entry < s.rva + min(s.virtual_size, s.raw_size)
                   for s in sections):
            raise ValueError("PE entry must be in a file-backed executable section")
        imports = _read_imports(read, sections, *directory(1))
        delay = _read_imports(read, sections, *directory(13), delay=True)
        relocations = _read_relocations(read, sections, *directory(5))
        tls = _read_tls(read, sections, base, *directory(9))
        unwind_rva, unwind_size = directory(3)
        unwind_entries = _unwind_count(sections, unwind_rva, unwind_size)
        load_config = _read_load_config(read, sections, base, *directory(10))
        exports = _read_exports(read, sections, *directory(0))
        image = Image(base, image_size, entry, tuple(sections), imports, delay, relocations, tls,
                      header_size, unwind_entries, load_config, unwind_rva, exports)
        if max_image_size is None:
            return image

        mapped = bytearray(image.size)
        view = memoryview(mapped)
        f.seek(0)
        if f.readinto(view[:header_size]) != header_size:
            raise ValueError("Incomplete PE header mapping")
        for section in image.sections:
            size = min(section.virtual_size, section.raw_size)
            if size:
                f.seek(section.raw_offset)
                if f.readinto(view[section.rva:section.rva + size]) != size:
                    raise ValueError("Incomplete PE section mapping")
        return image, mapped


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(asdict(read_image(args.image)), indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
