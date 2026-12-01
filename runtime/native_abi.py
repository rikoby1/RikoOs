"""Shared ctypes definitions for the native Win64 gateway."""
import ctypes
from pathlib import Path
import subprocess
import sys


SOURCE = Path(__file__).with_name("native_gateway.rs")
FILE_HOST = ctypes.CFUNCTYPE(ctypes.c_uint64, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint64),
                            ctypes.c_size_t, ctypes.POINTER(ctypes.c_uint32))


class ModuleInitializer(ctypes.Structure):
    _fields_ = [
        ("base", ctypes.c_size_t), ("entry", ctypes.c_size_t),
        ("callbacks", ctypes.POINTER(ctypes.c_size_t)), ("count", ctypes.c_size_t),
        ("writable_rva", ctypes.c_size_t), ("writable_size", ctypes.c_size_t),
    ]


class CrtImage(ctypes.Structure):
    _fields_ = [(name, ctypes.c_size_t) for name in (
        "code_rva", "code_size", "table_rva", "table_size", "image_size", "unwind_rva", "unwind_count",
    )]


class TlsInput(ctypes.Structure):
    _fields_ = [
        ("template", ctypes.c_void_p), ("size", ctypes.c_size_t),
        ("slot", ctypes.c_size_t), ("alignment", ctypes.c_size_t),
    ]


def build_native(folder):
    folder.mkdir(parents=True, exist_ok=True)
    library = folder / ("native_gateway.dll" if sys.platform == "win32" else "libnative_gateway.so")
    subprocess.run(["rustc", "--edition=2021", "--crate-type=cdylib", "-C", "opt-level=2",
                    "-o", library, SOURCE], check=True)
    return ctypes.CDLL(str(library))
