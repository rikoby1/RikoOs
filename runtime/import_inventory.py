"""Classify local PE imports without exporting a title's symbol list."""
import argparse
from collections import Counter
import json
from pathlib import Path

from .guest import SystemCalls
from .file_calls import CREATE_FILE2
from .native_exports import (CURRENT_PROCESS_SYMBOL, FILE_SYMBOLS, PHYSICAL_SYMBOLS, THREAD_SYMBOLS,
                             TIME_SYMBOLS, VMEM_QUERY_SYMBOL, VMEM_SYMBOLS, WIN32_SYMBOLS, XMEM_SYMBOLS)
from .pe_image import read_image

LIBRARIES = {
    "platform": {"acphal", "advapi32", "bcrypt", "chad"},
    "graphics": {"amd_fidelityfx_loader_xbox", "d3d12_xs", "xboxbvhbuilder", "xg_xs"},
    "media": {"bink2scarlett", "mfplat", "mfreadwrite", "xapu"},
    "network": {"libhttpclient.gdk", "winhttp", "ws2_32"},
    "input": {"gameinput"},
    "storage": {"xcrdapi"},
    "memory": {"xmem"},
    "runtime": {"msvcp140", "vcruntime140", "vcruntime140_1"},
}
CATEGORY = {dll + ".dll": category for category, names in LIBRARIES.items() for dll in names}


def category(dll):
    dll = dll.lower()
    if dll.startswith("api-ms-win-crt-"):
        return "runtime"
    if dll.startswith("api-ms-win-core-"):
        return "win32_core"
    if dll.startswith("ext-ms-win-rtcore-ntuser-"):
        return "windowing"
    return CATEGORY.get(dll, "unclassified")


def summarize(imports):
    counts = Counter(category(item.dll) for item in imports)
    dll_counts = Counter(category(dll) for dll in {i.dll.lower() for i in imports})
    covered = SystemCalls(None).exports
    native_exports = set(WIN32_SYMBOLS + TIME_SYMBOLS + (CURRENT_PROCESS_SYMBOL,))
    file_exports = set(FILE_SYMBOLS) | {CREATE_FILE2}
    thread_exports = set(THREAD_SYMBOLS)
    xmem_exports = set(XMEM_SYMBOLS + PHYSICAL_SYMBOLS)
    vmem_exports = set(VMEM_SYMBOLS + (VMEM_QUERY_SYMBOL,))
    native_counts = Counter(category(i.dll) for i in imports if (i.dll.lower(), i.symbol) in native_exports)
    return {
        "categories": {key: {"imports": count, "dlls": dll_counts[key],
                             "native_win32_candidates": native_counts[key]}
                       for key, count in sorted(counts.items())},
        "synthetic_system_calls": sum((i.dll.lower(), i.symbol) in covered for i in imports),
        "native_thread_candidates": sum((i.dll.lower(), i.symbol) in thread_exports for i in imports),
        "native_xmem_candidates": sum((i.dll.lower(), i.symbol) in xmem_exports for i in imports),
        "native_vmem_candidates": sum((i.dll.lower(), i.symbol) in vmem_exports for i in imports),
        "native_file_candidates": sum((i.dll.lower(), i.symbol) in file_exports for i in imports),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    img = read_image(parser.parse_args().image)
    print(json.dumps({"standard": summarize(img.imports), "delay": summarize(img.delay_imports)}, indent=2))


if __name__ == "__main__":
    main()
