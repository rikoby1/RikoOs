"""Named prototype Win64 host exports available from the native fixture library."""

from .file_calls import FILE_API, HANDLE_API

WIN32_SYMBOLS = (
    ("api-ms-win-core-processthreads-l1-1-0.dll", "GetCurrentProcessId"),
    ("api-ms-win-core-processthreads-l1-1-0.dll", "GetCurrentThreadId"),
    ("api-ms-win-core-errorhandling-l1-1-0.dll", "GetLastError"),
    ("api-ms-win-core-errorhandling-l1-1-0.dll", "SetLastError"),
    ("api-ms-win-core-profile-l1-1-0.dll", "QueryPerformanceFrequency"),
    ("api-ms-win-core-profile-l1-1-0.dll", "QueryPerformanceCounter"),
)

FILE_SYMBOLS = (
    (FILE_API, "CreateFileW"),
    (FILE_API, "ReadFile"),
    (FILE_API, "GetFileSizeEx"),
    (FILE_API, "SetFilePointerEx"),
    (HANDLE_API, "CloseHandle"),
)

THREAD_SYMBOLS = (
    ("api-ms-win-core-processthreads-l1-1-0.dll", "TlsAlloc"),
    ("api-ms-win-core-processthreads-l1-1-0.dll", "TlsGetValue"),
    ("api-ms-win-core-processthreads-l1-1-0.dll", "TlsSetValue"),
    ("api-ms-win-core-processthreads-l1-1-0.dll", "TlsFree"),
    ("api-ms-win-core-heap-l1-1-0.dll", "GetProcessHeap"),
    ("api-ms-win-core-heap-l1-1-0.dll", "HeapAlloc"),
    ("api-ms-win-core-heap-l1-1-0.dll", "HeapFree"),
)


FLS_SYMBOLS = tuple(("api-ms-win-core-fibers-l1-1-0.dll", name)
                    for name in ("FlsAlloc", "FlsGetValue", "FlsSetValue", "FlsFree"))


TIME_SYMBOLS = (
    ("api-ms-win-core-sysinfo-l1-1-0.dll", "GetTickCount64"),
    ("api-ms-win-core-sysinfo-l1-1-0.dll", "GetSystemTimeAsFileTime"),
    ("api-ms-win-core-sysinfo-l1-2-0.dll", "GetSystemTimePreciseAsFileTime"),
)


XMEM_SYMBOLS = (
    ("xmem.dll", "XMemAllocDefault"),
    ("xmem.dll", "XMemFreeDefault"),
)


VMEM_SYMBOLS = (
    ("api-ms-win-core-memory-l1-1-0.dll", "VirtualAlloc"),
    ("api-ms-win-core-memory-l1-1-0.dll", "VirtualFree"),
)


PHYSICAL_SYMBOLS = (
    ("xmem.dll", "XMemAllocatePhysicalPages"),
    ("xmem.dll", "XMemFreePhysicalPages"),
)


VMEM_QUERY_SYMBOL = ("api-ms-win-core-memory-l1-1-0.dll", "VirtualQueryEx")
CURRENT_PROCESS_SYMBOL = ("api-ms-win-core-processthreads-l1-1-0.dll", "GetCurrentProcess")


PROCESSOR_SYMBOLS = (
    ("api-ms-win-core-processthreads-l1-1-0.dll", "GetCurrentThread"),
    ("api-ms-win-core-processthreads-l1-1-0.dll", "GetProcessId"),
    ("api-ms-win-core-processthreads-l1-1-1.dll", "IsProcessorFeaturePresent"),
)


POINTER_SYMBOLS = tuple(("api-ms-win-core-util-l1-1-0.dll", name)
                        for name in ("EncodePointer", "DecodePointer"))


CALENDAR_SYMBOLS = (
    ("api-ms-win-core-sysinfo-l1-1-0.dll", "GetLocalTime"),
    ("api-ms-win-core-timezone-l1-1-0.dll", "FileTimeToSystemTime"),
    ("api-ms-win-core-timezone-l1-1-0.dll", "SystemTimeToFileTime"),
    ("api-ms-win-crt-time-l1-1-0.dll", "_time64"),
    ("api-ms-win-crt-time-l1-1-0.dll", "_difftime64"),
)


EXCEPTION_STARTUP_SYMBOLS = (
    ("api-ms-win-core-processthreads-l1-1-1.dll", "GetCurrentThreadStackLimits"),
    ("api-ms-win-core-errorhandling-l1-1-0.dll", "SetUnhandledExceptionFilter"),
)


CRT_RUNTIME_API = "api-ms-win-crt-runtime-l1-1-0.dll"
CRT_HEAP_API = "api-ms-win-crt-heap-l1-1-0.dll"
CRT_SYMBOLS = (
    (CRT_RUNTIME_API, "_initterm_e"),
    (CRT_RUNTIME_API, "_initterm"),
    (CRT_RUNTIME_API, "_errno"),
    (CRT_HEAP_API, "malloc"),
    (CRT_HEAP_API, "calloc"),
    (CRT_HEAP_API, "realloc"),
    (CRT_HEAP_API, "free"),
)


CRT_TRIG_SYMBOLS = tuple(("api-ms-win-crt-math-l1-1-0.dll", name) for name in (
    "acos", "acosf", "asin", "asinf", "atan", "atanf", "cbrtf", "cos", "cosf",
    "sin", "sinf", "tan", "tanf", "atan2", "atan2f",
))


CRT_LOG_REMAINDER_SYMBOLS = tuple(("api-ms-win-crt-math-l1-1-0.dll", name) for name in (
    "log", "logf", "log2", "log2f", "log10f", "fmod", "fmodf", "remainderf", "erff",
))


CRT_EXIT_SYMBOLS = tuple((CRT_RUNTIME_API, name) for name in (
    "_initialize_onexit_table", "_register_onexit_function", "_execute_onexit_table",
))


CRT_PROCESS_EXIT = tuple((CRT_RUNTIME_API, name) for name in ("_crt_atexit", "_set_errno"))


UNWIND_PC = ("api-ms-win-core-rtlsupport-l1-1-0.dll", "RtlPcToFileHeader")
UNWIND_VIRTUAL = ("api-ms-win-core-rtlsupport-l1-1-0.dll", "RtlVirtualUnwind")
UNWIND_CAPTURE = ("api-ms-win-core-rtlsupport-l1-1-0.dll", "RtlCaptureContext")
UNWIND_LOOKUP = ("api-ms-win-core-rtlsupport-l1-1-0.dll", "RtlLookupFunctionEntry")


MODULE_SYMBOLS = tuple(("api-ms-win-core-libraryloader-l1-2-0.dll", name)
                       for name in ("GetModuleHandleA", "GetModuleHandleW", "GetProcAddress"))


CRT_MATH_SYMBOLS = tuple(("api-ms-win-crt-math-l1-1-0.dll", name) for name in (
    "floor", "floorf", "ceil", "ceilf", "trunc", "truncf", "round", "roundf",
    "fabs", "fabsf", "copysign", "copysignf", "sqrt", "sqrtf",
))


WIN32_CLOCK_SYMBOLS = (
    ("api-ms-win-core-synch-l1-2-0.dll", "Sleep"),
    ("api-ms-win-core-sysinfo-l1-1-0.dll", "GetSystemTime"),
)


PROCESS_SYMBOLS = (
    ("api-ms-win-core-processenvironment-l1-1-0.dll", "GetCommandLineA"),
    (CRT_RUNTIME_API, "_configure_narrow_argv"),
    (CRT_RUNTIME_API, "__p___argc"),
    (CRT_RUNTIME_API, "__p___argv"),
    (CRT_RUNTIME_API, "_initialize_narrow_environment"),
    (CRT_RUNTIME_API, "_get_initial_narrow_environment"),
    (CRT_RUNTIME_API, "_get_errno"),
)


WINMAIN_COMMAND_LINE = (CRT_RUNTIME_API, "_get_narrow_winmain_command_line")


CRT_CTYPE_SYMBOLS = tuple(("api-ms-win-crt-string-l1-1-0.dll", name) for name in (
    "isalnum", "isalpha", "isdigit", "islower", "isupper", "isspace", "isxdigit", "tolower", "toupper",
))
CRT_STRING_SYMBOLS = tuple(("vcruntime140.dll", name) for name in (
    "memchr", "memcmp", "wcsrchr",
)) + tuple(("api-ms-win-crt-string-l1-1-0.dll", name) for name in (
    "strcmp", "strlen", "strncmp", "wcscmp", "wcslen", "wcsncpy", "wcsnlen",
))


CRT_DECOMPOSE_SYMBOLS = tuple(("api-ms-win-crt-math-l1-1-0.dll", name) for name in (
    "modf", "modff", "frexp", "_isnan",
))

CRT_INTEGER_SYMBOLS = tuple(("api-ms-win-crt-convert-l1-1-0.dll", name) for name in (
    "strtol", "strtoul", "strtoll", "strtoull", "_strtoi64", "_strtoui64", "atoi", "atol", "atoll",
))

CRT_STRNCAT = ("api-ms-win-crt-string-l1-1-0.dll", "strncat")


CRT_NARROW_STRING_SYMBOLS = tuple(("api-ms-win-crt-string-l1-1-0.dll", name) for name in (
    "strcspn", "strpbrk", "strcpy", "strcat", "strncpy",
))


SYNC_SYMBOLS = tuple(("api-ms-win-core-synch-l1-1-0.dll", name) for name in (
    "InitializeCriticalSection", "InitializeCriticalSectionAndSpinCount", "InitializeCriticalSectionEx",
    "EnterCriticalSection", "TryEnterCriticalSection", "LeaveCriticalSection", "DeleteCriticalSection",
))


CONDITION_SYMBOLS = tuple(("api-ms-win-core-synch-l1-2-0.dll", name) for name in (
    "InitializeConditionVariable", "SleepConditionVariableCS", "WakeConditionVariable", "IsProcessorFeaturePresent", "WakeAllConditionVariable",
))


SRW_SYMBOLS = tuple(("api-ms-win-core-synch-l1-1-0.dll", name) for name in (
    "InitializeSRWLock", "AcquireSRWLockExclusive", "TryAcquireSRWLockExclusive",
    "ReleaseSRWLockExclusive", "AcquireSRWLockShared", "TryAcquireSRWLockShared",
    "ReleaseSRWLockShared",
)) + (("api-ms-win-core-synch-l1-2-0.dll", "SleepConditionVariableSRW"),)


# Explicit equivalent entries used by title DLLs. No provider-agnostic name fallback.
_KERNEL32_EXPORTS = frozenset({
    "GetCurrentProcessId", "GetCurrentThreadId", "GetCurrentProcess", "GetLastError",
    "GetSystemTimeAsFileTime", "QueryPerformanceCounter", "CreateFileW", "ReadFile", "CloseHandle",
    "GetModuleHandleW", "GetProcAddress", "RtlLookupFunctionEntry",
    "InitializeCriticalSection", "EnterCriticalSection", "LeaveCriticalSection", "DeleteCriticalSection",
    "IsProcessorFeaturePresent", "WakeAllConditionVariable", "AcquireSRWLockExclusive", "ReleaseSRWLockExclusive",
    "SetUnhandledExceptionFilter", "SleepConditionVariableSRW", "RtlCaptureContext",
    "FlsAlloc", "FlsGetValue", "FlsSetValue", "FlsFree",
})
NATIVE_ALIASES = {("kernel32.dll", key[1]): key
                  for key in WIN32_SYMBOLS + TIME_SYMBOLS + FILE_SYMBOLS + MODULE_SYMBOLS + SYNC_SYMBOLS + CONDITION_SYMBOLS + SRW_SYMBOLS + PROCESSOR_SYMBOLS + EXCEPTION_STARTUP_SYMBOLS + FLS_SYMBOLS
                  + (CURRENT_PROCESS_SYMBOL, UNWIND_LOOKUP, UNWIND_PC, UNWIND_CAPTURE) if key[1] in _KERNEL32_EXPORTS}


KNOWN_NATIVE_IMPORTS = frozenset(
    WIN32_SYMBOLS + FILE_SYMBOLS + THREAD_SYMBOLS + FLS_SYMBOLS + TIME_SYMBOLS + XMEM_SYMBOLS
    + VMEM_SYMBOLS + PHYSICAL_SYMBOLS + CRT_SYMBOLS + CRT_EXIT_SYMBOLS + CRT_PROCESS_EXIT + CRT_MATH_SYMBOLS + CRT_TRIG_SYMBOLS + CRT_LOG_REMAINDER_SYMBOLS + CRT_CTYPE_SYMBOLS + CRT_STRING_SYMBOLS + CRT_NARROW_STRING_SYMBOLS + CRT_DECOMPOSE_SYMBOLS + CRT_INTEGER_SYMBOLS + (CRT_STRNCAT,) + MODULE_SYMBOLS + SYNC_SYMBOLS + CONDITION_SYMBOLS + SRW_SYMBOLS + PROCESSOR_SYMBOLS + EXCEPTION_STARTUP_SYMBOLS + POINTER_SYMBOLS + CALENDAR_SYMBOLS + WIN32_CLOCK_SYMBOLS + PROCESS_SYMBOLS + (VMEM_QUERY_SYMBOL, CURRENT_PROCESS_SYMBOL, UNWIND_LOOKUP, UNWIND_PC, UNWIND_CAPTURE, WINMAIN_COMMAND_LINE)
) | NATIVE_ALIASES.keys()
FIXTURE_ONLY_IMPORTS = frozenset({("xcrdapi.dll", "DStorageGetFactory")})


def win32_bindings(lookup, *, files=False, thread=False, xmem=False, vmem=False, crt=False, unwind=False, modules=False, sync=False, unwind_snapshot=False):
    """Convert the native export IDs into named IAT targets."""
    bindings = {}
    groups = [(1, WIN32_SYMBOLS), (19, TIME_SYMBOLS), (29, (CURRENT_PROCESS_SYMBOL,)), (55, WIN32_CLOCK_SYMBOLS), (120, PROCESSOR_SYMBOLS), (123, POINTER_SYMBOLS), (152, CALENDAR_SYMBOLS), (159, EXCEPTION_STARTUP_SYMBOLS)]
    if files:
        groups.append((7, FILE_SYMBOLS))
    if thread:
        groups.extend(((12, THREAD_SYMBOLS), (174, FLS_SYMBOLS)))
    if xmem:
        groups.extend(((22, XMEM_SYMBOLS), (26, PHYSICAL_SYMBOLS)))
    if vmem:
        groups.extend(((24, VMEM_SYMBOLS), (28, (VMEM_QUERY_SYMBOL,))))
    if crt:
        groups.extend(((30, CRT_SYMBOLS), (41, CRT_MATH_SYMBOLS), (57, PROCESS_SYMBOLS), (64, CRT_CTYPE_SYMBOLS), (84, CRT_EXIT_SYMBOLS), (128, CRT_TRIG_SYMBOLS), (143, CRT_LOG_REMAINDER_SYMBOLS), (157, CRT_PROCESS_EXIT), (161, CRT_STRING_SYMBOLS), (171, (WINMAIN_COMMAND_LINE,)), (178, CRT_NARROW_STRING_SYMBOLS), (183, CRT_DECOMPOSE_SYMBOLS), (187, (CRT_STRNCAT,)), (188, CRT_INTEGER_SYMBOLS)))
    if unwind:
        groups.extend(((37, (UNWIND_LOOKUP,)), (119, (UNWIND_PC,)), (172, (UNWIND_CAPTURE,))))
    if unwind_snapshot:
        groups.append((173, (UNWIND_VIRTUAL,)))
    if modules:
        groups.append((38, MODULE_SYMBOLS))
    if sync:
        groups.extend(((73, SYNC_SYMBOLS), (80, CONDITION_SYMBOLS), (111, SRW_SYMBOLS)))
    for start, symbols in groups:
        for index, key in enumerate(symbols, start):
            address = lookup(index)
            if type(address) is not int or not 0 < address < 1 << 64:
                raise ValueError(f"Native runtime export missing: {key[1]}")
            bindings[key] = address
    bindings.update({alias: bindings[key] for alias, key in NATIVE_ALIASES.items() if key in bindings})
    return bindings
