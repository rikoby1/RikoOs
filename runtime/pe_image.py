"""Read-only section mapping plan for a candidate Scarlett executable."""
import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import struct


@dataclass(frozen=True)
class Section:
    name: str
    rva: int
    virtual_size: int
    raw_offset: int
    raw_size: int
    flags: int


@dataclass(frozen=True)
class Image:
    base: int
    size: int
    entry: int
    sections: tuple[Section, ...]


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
    return Image(base, image_size, entry, tuple(sections))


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
