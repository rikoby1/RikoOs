"""Read a known Navi21 texture asset into a linear RGBA8 upload payload."""
import ctypes as C
from functools import lru_cache
from pathlib import Path
import subprocess

from .stream import StreamError, read_request


@lru_cache(maxsize=2)
def _detiler(library):
    detile = C.CDLL(str(library)).riko_detile_rgba8
    detile.argtypes = (C.c_char_p, C.c_size_t, C.c_void_p, C.c_size_t, C.c_uint, C.c_uint)
    detile.restype = C.c_int
    return detile


def read_navi21_rgba8(source, offset, stored_size, width, height, *, library):
    """Load a single 64 KiB S-swizzled mip with one slice and no pipe XOR."""
    if not 1 <= width <= 2048 or not 1 <= height <= 2048:
        raise StreamError("Navi21 texture dimensions are outside the supported range")
    provider = Path(library)
    if not provider.is_absolute():
        raise StreamError("Texture layout requires an absolute host library path")
    try:
        detile = _detiler(provider.resolve(strict=True))
    except (OSError, AttributeError) as error:
        raise StreamError(f"Navi21 detiler is unavailable: {error}") from error
    tiled = read_request(source, offset, stored_size, stored_size, "raw")
    linear = C.create_string_buffer(width * height * 4)
    if detile(tiled, len(tiled), linear, len(linear), width, height):
        raise StreamError("Navi21 texture does not match its declared RGBA8 layout")
    return linear.raw


def read_bcpack_bc1_rgba8(source, offset, stored_size, width, height, *, decoder):
    """Load one explicitly linear, UNORM BC1 BCPack chunk as tightly packed RGBA8."""
    if not 1 <= width <= 2048 or not 1 <= height <= 2048:
        raise StreamError("BCPack texture dimensions are outside the supported range")
    decoder = Path(decoder)
    if not decoder.is_absolute():
        raise StreamError("BCPack requires an absolute host decoder path")
    encoded = read_request(source, offset, stored_size, stored_size, "raw")
    try:
        result = subprocess.run([decoder, str(width), str(height)], input=encoded,
                                capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        raise StreamError(f"BCPack decoder failed: {error}") from error
    if result.returncode or len(result.stdout) != width * height * 4:
        detail = result.stderr.decode("utf-8", errors="replace").strip()[:512]
        raise StreamError(f"BCPack decode failed ({result.returncode}): {detail}")
    return result.stdout
