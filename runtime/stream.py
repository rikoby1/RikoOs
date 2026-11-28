"""Bounded, read-only host backend for raw and zlib storage requests."""
import os
from pathlib import Path
import stat
import zlib

MAX_REQUEST = 32 * 1024 * 1024


class StreamError(Exception):
    pass


def read_request(path: Path, offset: int, stored_size: int, decoded_size: int, codec: str) -> bytes:
    """Return a complete payload or fail without publishing partial output."""
    if codec not in ("raw", "zlib"):
        raise StreamError(f"Unsupported storage codec: {codec}")
    if not 0 <= offset <= (1 << 63) - 1 or not (
        0 <= stored_size <= MAX_REQUEST and 0 <= decoded_size <= MAX_REQUEST
    ):
        raise StreamError("Request outside the storage limits")
    if codec == "raw" and stored_size != decoded_size:
        raise StreamError("Raw request sizes differ")

    try:
        with path.open("rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise StreamError("Storage source must be a regular file")
            if offset > info.st_size or stored_size > info.st_size - offset:
                raise StreamError("Request exceeds the storage file")
            source.seek(offset)
            payload = source.read(stored_size)
    except OSError as exc:
        raise StreamError(f"Storage read failed: {exc}") from exc
    if len(payload) != stored_size:
        raise StreamError("Short storage read")
    if codec == "raw":
        return payload
    return inflate_exact(payload, decoded_size)


def inflate_exact(payload, decoded_size, *, raw=False):
    if len(payload) > MAX_REQUEST or not 0 <= decoded_size <= MAX_REQUEST:
        raise StreamError("Zlib request exceeds the host limit")
    decoder = zlib.decompressobj(-zlib.MAX_WBITS if raw else zlib.MAX_WBITS)
    try:
        decoded = decoder.decompress(payload, decoded_size + 1)
    except zlib.error as exc:
        raise StreamError(f"Invalid zlib stream: {exc}") from exc
    if len(decoded) != decoded_size:
        raise StreamError("Decoded size differs from the request")
    if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise StreamError("Request must contain exactly one complete zlib stream")
    return decoded
