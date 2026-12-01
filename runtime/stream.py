"""Bounded read-only storage, with an optional GDeflate host codec."""
import ctypes
from functools import lru_cache
import os
from pathlib import Path
import stat
from typing import Protocol
import zlib

MAX_REQUEST = 32 * 1024 * 1024


class StreamError(Exception):
    pass


class ReadAtSource(Protocol):
    def read_at(self, offset: int, size: int) -> bytes: ...


def read_file_at(source, offset, size):
    """Read from an open regular file without changing its logical cursor."""
    info = os.fstat(source.fileno())
    if not stat.S_ISREG(info.st_mode):
        raise StreamError("Storage source must be a regular file")
    if offset < 0 or size < 0 or offset > info.st_size or size > info.st_size - offset:
        raise StreamError("Request exceeds the storage file")
    if hasattr(os, "pread"):
        return os.pread(source.fileno(), size, offset)
    position = source.tell()
    try:
        source.seek(offset)
        return source.read(size)
    finally:
        source.seek(position)


def read_request(source: Path | ReadAtSource, offset: int, stored_size: int, decoded_size: int, codec: str) -> bytes:
    """Return a complete payload or fail without publishing partial output."""
    if codec not in ("raw", "zlib", "gdeflate"):
        raise StreamError(f"Unsupported storage codec: {codec}")
    if not 0 <= offset <= (1 << 63) - 1 or not (
        0 <= stored_size <= MAX_REQUEST and 0 <= decoded_size <= MAX_REQUEST
    ):
        raise StreamError("Request outside the storage limits")
    if codec == "raw" and stored_size != decoded_size:
        raise StreamError("Raw request sizes differ")

    try:
        if isinstance(source, Path):
            with source.open("rb") as stream:
                payload = read_file_at(stream, offset, stored_size)
        else:
            payload = source.read_at(offset, stored_size)
    except OSError as exc:
        raise StreamError(f"Storage read failed: {exc}") from exc
    if len(payload) != stored_size:
        raise StreamError("Short storage read")
    if codec == "raw":
        return payload
    if codec == "gdeflate":
        return inflate_gdeflate(payload, decoded_size)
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


@lru_cache(maxsize=1)
def _gdeflate_decoder(library):
    decoder = ctypes.CDLL(str(library)).riko_gdeflate_decode
    decoder.argtypes = (ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t)
    decoder.restype = ctypes.c_int
    return decoder


def require_gdeflate():
    library = os.environ.get("RIKO_GDEFLATE_LIBRARY")
    if not library or not Path(library).is_absolute():
        raise StreamError("GDeflate requires an explicit absolute host codec path")
    try:
        return _gdeflate_decoder(Path(library).resolve(strict=True))
    except (OSError, AttributeError) as exc:
        raise StreamError(f"GDeflate host codec is unavailable: {exc}") from exc


def inflate_gdeflate(payload, decoded_size):
    if not 0 < len(payload) <= MAX_REQUEST or not 0 < decoded_size <= MAX_REQUEST:
        raise StreamError("GDeflate request exceeds the host limit")
    decoder = require_gdeflate()
    output = ctypes.create_string_buffer(decoded_size)
    status = decoder(payload, len(payload), output, decoded_size)
    if status == 2:
        raise MemoryError("GDeflate decoder allocation failed")
    if status:
        raise StreamError("Malformed GDeflate stream or decoded size mismatch")
    return output.raw


def gdeflate_size(payload):
    if len(payload) < 12 or payload[:2] != b"\x04\xfb":
        raise StreamError("Invalid GDeflate header")
    count = int.from_bytes(payload[2:4], "little")
    options = int.from_bytes(payload[4:8], "little")
    tail = options >> 2
    size = (count - 1) * 65536 + (tail or 65536)
    if not count or options & 3 != 1 or tail >= 65536 or not 0 < size <= MAX_REQUEST:
        raise StreamError("Invalid GDeflate decoded size")
    return size
