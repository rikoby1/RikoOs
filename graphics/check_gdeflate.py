"""Round-trip a Microsoft GDeflate fixture through the host storage reader."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from runtime.stream import StreamError, read_request

from .check import BUILD, build


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    args = parser.parse_args()
    directory = BUILD.with_name(BUILD.name + "-gdeflate")
    renderer = build(directory=directory, configure=(f"-DRIKO_DIRECTSTORAGE_SOURCE={args.source.resolve(strict=True)}",))
    generator = renderer.with_name("riko_gdeflate_fixture" + renderer.suffix)
    library = renderer.with_name("riko_gdeflate.dll" if os.name == "nt" else "libriko_gdeflate.so")
    os.environ["RIKO_GDEFLATE_LIBRARY"] = str(library)
    size = 2 * 65536 + 513
    original = bytes((i * 11 + i // 509) & 255 for i in range(size))
    with tempfile.TemporaryDirectory() as folder:
        fixture = Path(folder) / "fixture.bin"
        subprocess.run([generator, fixture], check=True, timeout=30)
        payload = fixture.read_bytes()
        fixture.write_bytes(b"offset" + payload)
        if read_request(fixture, 6, len(payload), size, "gdeflate") != original:
            raise RuntimeError("GDeflate round-trip differs from the original data")
        tests = ((payload[:-1], size), (payload, size - 1), (payload[:12] + b"\xff" * 4 + payload[16:], size))
        for damaged, capacity in tests:
            fixture.write_bytes(damaged)
            try:
                read_request(fixture, 0, len(damaged), capacity, "gdeflate")
            except StreamError:
                continue
            raise RuntimeError("Malformed GDeflate input was accepted")
    print(f"GDeflate {size}-byte round-trip passed; three malformed requests rejected")


if __name__ == "__main__":
    main()
