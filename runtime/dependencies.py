"""Resolve export candidates and transitive imports from adjacent AMD64 DLL metadata."""
from collections import Counter, defaultdict
from pathlib import Path
import stat

from .import_inventory import category
from .native_exports import BOUNDED_NATIVE_IMPORTS, FIXTURE_ONLY_IMPORTS, KNOWN_NATIVE_IMPORTS, NATIVE_ALIASES
from .pe_image import read_library


MAX_MODULES = 128
MAX_FORWARD_DEPTH = 32


_KERNEL32_FAMILIES = {
    symbol: family
    for family, names in {
        "win32.file": "SetFilePointer CreateFileA CreateFileW WriteFile ReadFile GetFileAttributesW",
        "win32.synch": ("SetEvent WaitForSingleObject CreateEventW DeleteCriticalSection LeaveCriticalSection "
                       "InitializeCriticalSection EnterCriticalSection SleepConditionVariableSRW WakeAllConditionVariable "
                       "AcquireSRWLockExclusive ReleaseSRWLockExclusive"),
        "win32.processthreads": "GetCurrentThreadId GetCurrentProcessId GetCurrentProcess GetStartupInfoW TerminateProcess",
        "win32.sysinfo": "GetSystemTimeAsFileTime IsProcessorFeaturePresent",
        "win32.threadpool": ("DisassociateCurrentThreadFromCallback CloseThreadpoolTimer WaitForThreadpoolTimerCallbacks "
                             "SetThreadpoolTimer CreateThreadpoolTimer CloseThreadpoolWork WaitForThreadpoolWorkCallbacks "
                             "SubmitThreadpoolWork CreateThreadpoolWork CallbackMayRunLong"),
        "win32.libraryloader": ("GetProcAddress DisableThreadLibraryCalls LoadLibraryExW LoadLibraryExA GetModuleFileNameW "
                               "FreeLibrary GetModuleHandleW LoadLibraryW"),
        "win32.errorhandling": "GetLastError SetUnhandledExceptionFilter UnhandledExceptionFilter",
        "win32.rtlsupport": "RtlVirtualUnwind RtlLookupFunctionEntry RtlCaptureContext",
        "win32.debug": "IsDebuggerPresent OutputDebugStringA",
        "win32.localization": "MultiByteToWideChar WideCharToMultiByte",
        "win32.handle": "CloseHandle",
        "win32.memory": "GlobalFree",
        "win32.interlocked": "InitializeSListHead",
        "win32.profile": "QueryPerformanceCounter",
    }.items()
    for symbol in names.split()
}


def import_family(dll, symbol=None):
    name = dll.casefold()
    if name == "kernel32.dll":
        return _KERNEL32_FAMILIES.get(symbol, "win32.kernel32")
    if name == "crypt32.dll":
        return "win32.crypto"
    if name == "xaudio2_9.dll":
        return "audio"
    for prefix, family in (("api-ms-win-crt-", "crt"), ("api-ms-win-core-", "win32")):
        if name.startswith(prefix):
            contract = name.removeprefix(prefix).split("-l", 1)[0]
            return f"{family}.{contract}"
    if name.startswith("vcruntime"):
        return "crt.vcruntime"
    if name.startswith("msvcp"):
        return "crt.cpp"
    return category(name)


def dependency_report(path, image, *, details=False):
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
            pending.append((name, library))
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
                if forwarded:
                    return "native_forwarder"
                return "native_alias" if key in NATIVE_ALIASES else "native_candidate"
            if key in FIXTURE_ONLY_IMPORTS:
                return "fixture_only"
            if key in BOUNDED_NATIVE_IMPORTS:
                return "bounded_native"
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

    missing_families = defaultdict(Counter)
    missing_providers = defaultdict(Counter)
    missing_by_importer = defaultdict(Counter)
    rows = []

    def count(importer, phase, imports, outcomes):
        for item in imports:
            symbol = item.symbol if item.symbol is not None else item.ordinal
            dll = item.dll.casefold()
            outcome = resolve(dll, symbol)
            outcomes[outcome] += 1
            if outcome not in {"native_candidate", "native_forwarder", "native_alias", "local_export", "local_forwarder"}:
                group = "main" if importer == "<exe>" else "adjacent"
                missing_families[group][import_family(dll, symbol)] += 1
                missing_providers[group][dll] += 1
                missing_by_importer[group][importer] += 1
            if details:
                rows.append({"importer": importer, "phase": phase, "dll": dll, "symbol": symbol, "outcome": outcome})

    direct, delayed, transitive = Counter(), Counter(), Counter()
    count("<exe>", "static", image.imports, direct)
    count("<exe>", "delay", image.delay_imports, delayed)
    while pending:
        name, library = pending.pop()
        count(name, "static", library.imports, transitive)
        count(name, "delay", library.delay_imports, transitive)
    report = {"direct": dict(direct), "delay": dict(delayed), "transitive": dict(transitive),
              "adjacent_modules_parsed": sum(module is not None for module in modules.values()),
              "rejected_modules": dict(rejected)}
    for key, values in (("missing_by_family", missing_families), ("missing_by_provider", missing_providers),
                        ("missing_by_importer", missing_by_importer)):
        report[key] = {scope: dict(sorted(counts.items())) for scope, counts in values.items()}
    if details:
        report["imports"] = rows
    return report
