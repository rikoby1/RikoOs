"""Bounded local inspection of plaintext shader records in an RPF9 prefix."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import struct

from runtime.stream import StreamError, inflate_exact

from .rdna2_exports import PARAMETER0, POSITION0, PRIMITIVE, candidate_exports
from .rdna2_scalar import UnsupportedInstruction, lower
from .rdna2_wave import COMPUTE_SHADER
from .shader_container import MAX_CONTAINER, ShaderFormatError, extract_native_stages

PREFIX_LIMIT = 8 * 1024 * 1024
NAME_TAIL = re.compile(rb"[A-Za-z0-9_:]{3,254}\x00")
TRAILER_FLAGS = {0x32, 0x40, 0x41}
OPAQUE_TRAILER_SIZE = 12


def shader_records(prefix, limit):
    """Yield complete DXBC records from a prefix, without decoding the archive TOC."""
    if not prefix.startswith(b"9FPR"):
        raise ValueError("Expected a shader RPF9 archive")
    view = memoryview(prefix)
    next_offset = 64
    remaining = limit
    for match in NAME_TAIL.finditer(prefix, 64):
        end_name = match.end() - 1
        header = end_name + 2
        if end_name < next_offset or header + 16 > len(view):
            continue
        candidates = range(max(next_offset, match.start() - 1), end_name - 3)
        if not any(prefix[start] == end_name - start and (
            65 <= prefix[start + 1] <= 90 or 97 <= prefix[start + 1] <= 122 or prefix[start + 1] == 95
        ) for start in candidates):
            continue
        compressed, _, repeated, decoded = struct.unpack_from("<IIII", view, header)
        start_data = header + 16
        end_data = start_data + compressed
        if (compressed != repeated or not 0 < compressed <= MAX_CONTAINER
                or not 32 <= decoded <= MAX_CONTAINER or end_data > len(view)):
            continue
        try:
            payload = inflate_exact(view[start_data:end_data], decoded, raw=True)
        except StreamError:
            # The observed record variants include an opaque trailer after DEFLATE.
            if prefix[end_name + 1] not in TRAILER_FLAGS or compressed <= OPAQUE_TRAILER_SIZE:
                continue
            try:
                payload = inflate_exact(view[start_data:end_data - OPAQUE_TRAILER_SIZE], decoded, raw=True)
            except StreamError:
                continue
        if payload[:4] == b"DXBC":
            yield payload
            next_offset = end_data
            remaining -= 1
            if remaining == 0:
                return


def summarize(path, limit=16):
    if not 1 <= limit <= 256:
        raise ValueError("Expected between 1 and 256 shader records")
    with path.open("rb") as source:
        prefix = source.read(PREFIX_LIMIT)
    stats = Counter()
    rejected = Counter()
    exports = Counter()
    for payload in shader_records(prefix, limit):
        stats["dxbc_records"] += 1
        try:
            stages = extract_native_stages(payload)
        except ShaderFormatError as exc:
            rejected[str(exc)] += 1
            continue
        stats["native_records"] += 1
        for stage in stages:
            stats["native_stages"] += 1
            stats[f"wave{stage.wave_size}"] += 1
            stats[f"dxil_kind_{stage.shader_kind}"] += 1
            if stage.shader_kind == COMPUTE_SHADER and stage.wave_size == 64:
                stats["wave64_compute_stages"] += 1
            if stage.shader_kind in (1, 13):
                targets = {item.target for item in candidate_exports(stage.code)}
                for label, present in (
                    ("pos0", POSITION0 in targets), ("primitive", PRIMITIVE in targets),
                    ("parameter", any(target >= PARAMETER0 for target in targets)),
                ):
                    if present:
                        exports[f"kind_{stage.shader_kind}_{label}"] += 1
            try:
                lower(stage.code)
                stats["supported_scalar_stages"] += 1
            except (UnsupportedInstruction, ValueError):
                stats["unsupported_scalar_stages"] += 1
    return {"prefix_bytes": len(prefix), "records": dict(stats), "format_rejections": dict(rejected),
            "stages_with_export_candidates": dict(exports)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--limit", type=int, default=16)
    args = parser.parse_args()
    print(json.dumps(summarize(args.path, args.limit), indent=2))


if __name__ == "__main__":
    main()
