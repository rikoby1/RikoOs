"""Read-only startup preflight for an AMD64 PE. No code or dependency is loaded."""
import argparse
from collections import Counter
import json
from pathlib import Path
import struct

from .amd64_unwind import (EXCEPTION_HANDLER, RUNTIME_FUNCTION_BYTES, TERMINATION_HANDLER,
                           resolve_unwind_chain)
from .guest import install_tls, patch_image, security_cookie_rva
from .import_inventory import category
from .native_exports import FIXTURE_ONLY_IMPORTS, KNOWN_NATIVE_IMPORTS
from .native_image import check_code_targets, page_permissions
from .pe_image import DEFAULT_IMAGE_LIMIT, map_image, read_image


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
    if image.load_config and (image.load_config.guard_flags or image.load_config.guard_targets_present):
        blockers.append("Load configuration guard features are unsupported")
    try:
        security_cookie_rva(image)
    except ValueError as exc:
        blockers.append(str(exc))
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


def startup_unwind(image, mapped):
    if not image.unwind_entries:
        return None

    def read(rva, size, *, executable=False):
        if rva <= 0 or size <= 0 or rva + size > len(mapped):
            raise ValueError("Unwind metadata exceeds the image")
        for section in image.sections:
            if section.rva <= rva and rva + size <= section.rva + min(section.raw_size, section.virtual_size):
                if executable and not section.flags & 0x20000000:
                    raise ValueError("AMD64 runtime function is outside executable sections")
                return memoryview(mapped)[rva:rva + size]
        raise ValueError("Unwind metadata is outside file-backed sections")

    imports = {item.iat_rva: item for item in (*image.imports, *image.delay_imports)}

    def handler_metadata(chain):
        try:
            thunk = read(chain.handler_rva, 6, executable=True)
        except ValueError:
            return {}
        if thunk[:2] != b"\xff\x25":
            return {}
        iat = chain.handler_rva + 6 + struct.unpack_from("<i", thunk, 2)[0]
        provider = imports.get(iat)
        if provider is None or provider.symbol is None:
            return {}
        data = {"handler_import": {"dll": provider.dll.lower(), "symbol": provider.symbol}}
        if provider.symbol == "__CxxFrameHandler4":
            info, = struct.unpack("<I", read(chain.handler_data_rva, 4))
            flags = read(info, 1)[0]
            if flags & 0x80:
                raise ValueError("Unsupported C++ FH4 function-info flags")
            data["fh4"] = {"unwind_map": bool(flags & 8), "try_map": bool(flags & 16),
                           "ehs": bool(flags & 32), "noexcept": bool(flags & 64)}
        return data

    callbacks = image.tls.callbacks if image.tls else ()
    targets = sorted([(image.entry, "entry"), *((rva, f"tls_{i}") for i, rva in enumerate(callbacks))])
    report = {}
    cursor = 0
    last_end = 0
    table = read(image.unwind_rva, image.unwind_entries * RUNTIME_FUNCTION_BYTES)
    for begin, end, unwind in struct.iter_unpack("<III", table):
        if begin < last_end or begin >= end or end > image.size:
            raise ValueError("Unsorted or invalid AMD64 runtime function table")
        last_end = end
        while cursor < len(targets) and targets[cursor][0] < end:
            rva, name = targets[cursor]
            cursor += 1
            if rva < begin:
                report[name] = {"status": "no_runtime_function"}
                continue
            try:
                chain = resolve_unwind_chain(
                    (begin, end, unwind), read, lambda start, stop: read(start, stop - start, executable=True),
                )
                report[name] = {"status": "metadata_parsed", "records": chain.records,
                                "exception_handler": bool(chain.handler_flags & EXCEPTION_HANDLER),
                                "termination_handler": bool(chain.handler_flags & TERMINATION_HANDLER)}
                if chain.handler_rva is not None:
                    report[name].update(handler_metadata(chain))
            except ValueError as exc:
                report[name] = {"status": "rejected", "reason": str(exc)}
    for _, name in targets[cursor:]:
        report[name] = {"status": "no_runtime_function"}
    return report


def stage_image(image, mapped):
    """Check relocation and TLS initialization in a private, non-executable bytearray."""
    check_code_targets(image, image.entry, *(image.tls.callbacks if image.tls else ()))
    tuple(page_permissions(image))
    import_slots = {item.iat_rva: bytes(mapped[item.iat_rva:item.iat_rva + 8])
                    for item in (*image.imports, *image.delay_imports)}
    # Force a relocation when supported without choosing a host executable address.
    base = image.base
    if image.relocations:
        step = 0x10000000
        base = base + step if base + step + image.size <= 1 << 64 else base - step
    patch_image(mapped, image, base, ())
    tls_bytes = callback_count = 0
    if image.tls:
        slot = 0  # Primary executable module.
        tls = image.tls
        template = install_tls(mapped, tls, slot)
        tls_bytes = len(template)
        if tls.callback_table_rva is not None:
            expected = (*(base + callback for callback in tls.callbacks), 0)
            actual = struct.unpack_from(f"<{len(expected)}Q", mapped, tls.callback_table_rva)
            if actual != expected:
                raise ValueError("Relocated PE TLS callback array does not match the image")
            callback_count = len(tls.callbacks)
    if any(mapped[rva:rva + 8] != original for rva, original in import_slots.items()):
        raise ValueError("Relocation or TLS setup changed an unbound IAT slot")
    return {"mode": "non_executable", "relocation_exercised": base != image.base,
            "tls_template_bytes": tls_bytes, "tls_callback_addresses_checked": callback_count,
            "unbound_iat_slots_preserved": len(import_slots)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--details", action="store_true", help="Include unresolved import names for local use")
    parser.add_argument("--dependencies", action="store_true", help="Inspect adjacent AMD64 DLL exports")
    parser.add_argument("--stage-image", action="store_true", help="Relocate a private non-executable copy")
    args = parser.parse_args()
    try:
        if args.stage_image:
            image, mapped = map_image(args.image)
        else:
            image = read_image(args.image)
        report = summarize_startup(image, details=args.details)
        if args.dependencies:
            from .dependencies import dependency_report

            report["dependency_plan"] = dependency_report(args.image, image, details=args.details)
        if args.stage_image:
            report["staged_image"] = stage_image(image, mapped)
            try:
                report["startup_unwind"] = startup_unwind(image, mapped)
            except ValueError as exc:
                report["startup_unwind"] = {"status": "rejected", "reason": str(exc)}
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
