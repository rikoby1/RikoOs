"""Read-only section mapping plan for a candidate Scarlett executable."""
import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import struct

IMPORT_DESCRIPTOR = struct.Struct("<IIIII")
ORDINAL_FLAG = 1 << 63
MAX_IMPORTS = 65536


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
class Image:
    base: int
    size: int
    entry: int
    sections: tuple[Section, ...]
    imports: tuple[Import, ...]


def _read_imports(read, sections, directory_rva, directory_size):
    if not directory_rva and not directory_size:
        return ()

    def backing(rva, size):
        for section in sections:
            available = min(section.virtual_size, section.raw_size)
            delta = rva - section.rva
            if 0 <= delta < available and size <= available - delta:
                return section.raw_offset + delta, available - delta
        raise ValueError("PE import points outside file-backed sections")

    def c_string(rva, prefix=0):
        offset, available = backing(rva, prefix + 1)
        raw = read(offset + prefix, min(available - prefix, 4096))
        value, separator, _ = raw.partition(b"\0")
        if not separator or not value or not value.isascii() or any(not 32 < c < 127 for c in value):
            raise ValueError("Invalid PE import name")
        return value.decode("ascii")

    if not directory_rva or not IMPORT_DESCRIPTOR.size <= directory_size <= 65536:
        raise ValueError("Invalid PE import directory")
    table_offset, _ = backing(directory_rva, directory_size)
    descriptors = read(table_offset, directory_size)
    imports = []
    used_slots = set()
    for cursor in range(0, directory_size - IMPORT_DESCRIPTOR.size + 1, IMPORT_DESCRIPTOR.size):
        lookup, time, forwarder, name, iat = IMPORT_DESCRIPTOR.unpack_from(descriptors, cursor)
        if not (lookup or time or forwarder or name or iat):
            return tuple(imports)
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


def read_image(path: Path) -> Image:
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
        if not 1 <= count <= 96 or not 112 <= optional_size <= 4096 or flags & 0x2000 or not flags & 2:
            raise ValueError("Unsupported PE section count, header size or image flags")

        optional = read(pe + 24, optional_size)
        if optional[:2] != b"\x0b\x02":
            raise ValueError("Expected PE32+ optional header")
        entry, = struct.unpack_from("<I", optional, 16)
        base, = struct.unpack_from("<Q", optional, 24)
        image_size, header_size = struct.unpack_from("<II", optional, 56)
        directory_count, = struct.unpack_from("<I", optional, 108)
        if directory_count > (len(optional) - 112) // 8:
            raise ValueError("PE data directories exceed the optional header")
        import_directory = struct.unpack_from("<II", optional, 120) if directory_count >= 2 else (0, 0)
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
        if not any(s.flags & 0x20000000 and s.rva <= entry < s.rva + min(s.virtual_size, s.raw_size)
                   for s in sections):
            raise ValueError("PE entry must be in a file-backed executable section")
        imports = _read_imports(read, sections, *import_directory)
        return Image(base, image_size, entry, tuple(sections), imports)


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
