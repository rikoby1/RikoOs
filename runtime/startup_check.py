"""Read-only startup preflight for an AMD64 PE. No code or dependency is loaded."""
import argparse
from collections import Counter
import json
from pathlib import Path

from .import_inventory import category
from .native_exports import FIXTURE_ONLY_IMPORTS, KNOWN_NATIVE_IMPORTS
from .native_image import check_code_targets, page_permissions
from .pe_image import DEFAULT_IMAGE_LIMIT, read_image


def summarize_startup(image, *, details=False):
    unresolved = Counter()
    fixture_only = Counter()
    candidates = Counter()
    unresolved_dlls = Counter()
    missing = []
    for phase, imports in (("static", image.imports), ("delay", image.delay_imports)):
        for item in imports:
            group = category(item.dll)
            key = item.dll.lower(), item.symbol if item.symbol is not None else item.ordinal
            if key in KNOWN_NATIVE_IMPORTS:
                candidates[group] += 1
            elif key in FIXTURE_ONLY_IMPORTS:
                fixture_only[group] += 1
            else:
                unresolved[group] += 1
                unresolved_dlls[key[0]] += 1
                if details:
                    missing.append({"phase": phase, "dll": key[0], "symbol": key[1]})

    blockers = []
    permission_ranges = None
    try:
        check_code_targets(image, image.entry, *(image.tls.callbacks if image.tls else ()))
        permission_ranges = len(tuple(page_permissions(image)))
    except ValueError as exc:
        blockers.append(str(exc))
    if image.size > DEFAULT_IMAGE_LIMIT:
        blockers.append("PE exceeds the current mapping size limit")
    if unresolved:
        blockers.append("Imports without a native symbol candidate")
    if fixture_only:
        blockers.append("Title-facing DirectStorage interface is unresolved")
    if image.delay_imports:
        blockers.append("Lazy delay imports are unavailable")
    if image.unwind_entries:
        blockers.append("Windows AMD64 unwind dispatch is unavailable")
    if image.load_config and image.load_config.guard_flags:
        blockers.append("Load configuration guard flags require validation")
    report = {
        "mode": "read_only",
        "image_bytes": image.size,
        "page_permission_ranges": permission_ranges,
        "relocations": len(image.relocations),
        "unwind_entries": image.unwind_entries,
        "load_configuration": None if not image.load_config else {
            "bytes": image.load_config.size,
            "security_cookie": image.load_config.security_cookie_rva is not None,
            "guard_flags": image.load_config.guard_flags,
            "guard_target_slots": image.load_config.guard_targets_present,
        },
        "tls": None if not image.tls else {
            "callbacks": len(image.tls.callbacks),
            "bytes": image.tls.template_size + image.tls.zero_fill,
            "alignment": image.tls.alignment,
        },
        "imports": {
            "static": len(image.imports),
            "delay": len(image.delay_imports),
            "native_symbol_candidates": dict(candidates),
            "fixture_only": dict(fixture_only),
            "unresolved": dict(unresolved),
            "unresolved_dll_count": len(unresolved_dlls),
        },
        "execution": "blocked" if blockers else "not_attempted",
        "blockers": blockers,
    }
    if details:
        report["unresolved_imports"] = missing
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--details", action="store_true", help="Include unresolved import names for local use")
    args = parser.parse_args()
    try:
        report = summarize_startup(read_image(args.image), details=args.details)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
