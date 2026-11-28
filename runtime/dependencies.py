"""Resolve export candidates and transitive imports from adjacent AMD64 DLL metadata."""
from collections import Counter, defaultdict
from pathlib import Path
import stat

from .native_exports import FIXTURE_ONLY_IMPORTS, KNOWN_NATIVE_IMPORTS
from .pe_image import read_library


MAX_MODULES = 128
MAX_FORWARD_DEPTH = 32


def dependency_report(path, image):
    root = Path(path).resolve(strict=True).parent
    files = defaultdict(list)
    for candidate in root.iterdir():
        if candidate.suffix.casefold() == ".dll":
            files[candidate.name.casefold()].append(candidate)
    modules = {}
    rejected = Counter()
    pending = []

    def open_module(name):
        if name in modules:
            return modules[name]
        found = files.get(name, ())
        if not found:
            return None
        if len(modules) >= MAX_MODULES:
            rejected["module_limit"] += 1
            return None
        library = None
        if len(found) != 1:
            rejected["ambiguous_filename"] += 1
        else:
            path = found[0]
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                    raise ValueError("Invalid adjacent DLL")
                library = read_library(path)
            except (OSError, ValueError):
                rejected["unreadable_or_invalid_pe"] += 1
        modules[name] = library
        if library is not None:
            pending.append(library)
        return library

    def resolve(dll, symbol):
        seen = set()
        forwarded = False
        for _ in range(MAX_FORWARD_DEPTH):
            key = dll, symbol
            if key in seen:
                return "forwarder_cycle"
            seen.add(key)
            if key in KNOWN_NATIVE_IMPORTS:
                return "native_forwarder" if forwarded else "native_candidate"
            if key in FIXTURE_ONLY_IMPORTS:
                return "fixture_only"
            library = open_module(dll)
            if library is None:
                return "missing_provider"
            target = library.exports.get(symbol)
            if target is None:
                return "missing_export"
            if target.rva is not None:
                return "local_forwarder" if forwarded else "local_export"
            provider, dot, name = target.forwarder.rpartition(".")
            if not dot or not provider or not name or not all(c.isalnum() or c in "-_." for c in provider):
                return "invalid_forwarder"
            dll = provider.casefold()
            if not dll.endswith(".dll"):
                dll += ".dll"
            if name.startswith("#"):
                ordinal = name[1:]
                if not ordinal.isdecimal() or len(ordinal) > 5 or int(ordinal) > 65535:
                    return "invalid_forwarder"
                symbol = int(ordinal)
            else:
                symbol = name
            forwarded = True
        return "forwarder_depth"

    def count(imports, outcomes):
        for item in imports:
            symbol = item.symbol if item.symbol is not None else item.ordinal
            outcomes[resolve(item.dll.casefold(), symbol)] += 1

    direct, delayed, transitive = Counter(), Counter(), Counter()
    count(image.imports, direct)
    count(image.delay_imports, delayed)
    while pending:
        library = pending.pop()
        count(library.imports, transitive)
        count(library.delay_imports, transitive)
    return {"direct": dict(direct), "delay": dict(delayed), "transitive": dict(transitive),
            "adjacent_modules_parsed": sum(module is not None for module in modules.values()),
            "rejected_modules": dict(rejected)}
