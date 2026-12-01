"""Named prototype Win64 host exports available from the native fixture library."""

from .file_calls import CREATE_FILE2, CREATE_FILE2_CALL, FILE_API, HANDLE_API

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

SLIST_INIT = ("api-ms-win-core-interlocked-l1-1-0.dll", "InitializeSListHead")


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
UNHANDLED_FILTER_SCOPED = ("api-ms-win-core-errorhandling-l1-1-0.dll", "UnhandledExceptionFilter")
DISABLE_THREAD_LIBRARY_CALLS_SCOPED = ("api-ms-win-core-libraryloader-l1-2-0.dll", "DisableThreadLibraryCalls")
GUEST_WORKER = ("riko-fixture.dll", "RunGuestWorker")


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
CRT_SCOPED_CEXIT = (CRT_RUNTIME_API, "_cexit")


UNWIND_PC = ("api-ms-win-core-rtlsupport-l1-1-0.dll", "RtlPcToFileHeader")
UNWIND_VIRTUAL = ("api-ms-win-core-rtlsupport-l1-1-0.dll", "RtlVirtualUnwind")
UNWIND_CAPTURE = ("api-ms-win-core-rtlsupport-l1-1-0.dll", "RtlCaptureContext")
UNWIND_LOOKUP = ("api-ms-win-core-rtlsupport-l1-1-0.dll", "RtlLookupFunctionEntry")


MODULE_SYMBOLS = tuple(("api-ms-win-core-libraryloader-l1-2-0.dll", name)
                       for name in ("GetModuleHandleA", "GetModuleHandleW", "GetProcAddress"))
MODULE_FILENAMES = tuple(("api-ms-win-core-libraryloader-l1-2-0.dll", name)
                         for name in ("GetModuleFileNameA", "GetModuleFileNameW"))
MODULE_HANDLE_EX_W = ("api-ms-win-core-libraryloader-l1-2-0.dll", "GetModuleHandleExW")
DYNAMIC_MODULE_SYMBOLS = (
    ("api-ms-win-core-libraryloader-l1-2-1.dll", "LoadLibraryA"),
    ("api-ms-win-core-libraryloader-l1-2-1.dll", "LoadLibraryW"),
    ("api-ms-win-core-libraryloader-l1-2-0.dll", "LoadLibraryExA"),
    ("api-ms-win-core-libraryloader-l1-2-0.dll", "LoadLibraryExW"),
    ("api-ms-win-core-libraryloader-l1-2-0.dll", "FreeLibrary"),
)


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
CRT_FOLDED_COMPARE = tuple(("api-ms-win-crt-string-l1-1-0.dll", name) for name in (
    "_stricmp", "_strnicmp", "_wcsnicmp",
))
CRT_TEXT_CONVERT = (
    ("api-ms-win-crt-convert-l1-1-0.dll", "_itoa"),
    ("api-ms-win-crt-string-l1-1-0.dll", "strtok_s"),
    ("api-ms-win-crt-string-l1-1-0.dll", "wcstok_s"),
)
CRT_CHECKED_STRINGS = tuple(("api-ms-win-crt-string-l1-1-0.dll", name) for name in (
    "strcpy_s", "strcat_s", "wcscpy_s", "wcscat_s",
))
CRT_WIDE_AND_BOUNDED = tuple(("api-ms-win-crt-string-l1-1-0.dll", name) for name in (
    "strncpy_s", "_wcsdup", "wcscoll", "_wcsicoll",
))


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
    "GetCurrentProcessId", "GetCurrentThreadId", "GetCurrentProcess", "GetLastError", "SetLastError",
    "GetSystemTimeAsFileTime", "QueryPerformanceCounter", "CreateFileW", "ReadFile", "CloseHandle",
    "GetFileSizeEx", "SetFilePointerEx", "CreateFile2",
    "GetModuleHandleW", "GetModuleFileNameA", "GetModuleFileNameW", "GetProcAddress", "RtlLookupFunctionEntry",
    "InitializeCriticalSection", "EnterCriticalSection", "LeaveCriticalSection", "DeleteCriticalSection",
    "IsProcessorFeaturePresent", "WakeAllConditionVariable", "AcquireSRWLockExclusive", "ReleaseSRWLockExclusive",
    "SetUnhandledExceptionFilter", "SleepConditionVariableSRW", "RtlCaptureContext", "DisableThreadLibraryCalls",
    "FlsAlloc", "FlsGetValue", "FlsSetValue", "FlsFree",
    "InitializeSListHead",
    "LoadLibraryA", "LoadLibraryW", "LoadLibraryExA", "LoadLibraryExW", "FreeLibrary", "GetModuleHandleExW",
})
NATIVE_ALIASES = {("kernel32.dll", key[1]): key
                  for key in WIN32_SYMBOLS + TIME_SYMBOLS + FILE_SYMBOLS + MODULE_SYMBOLS + SYNC_SYMBOLS + CONDITION_SYMBOLS + SRW_SYMBOLS + PROCESSOR_SYMBOLS + EXCEPTION_STARTUP_SYMBOLS + FLS_SYMBOLS
                  + MODULE_FILENAMES + DYNAMIC_MODULE_SYMBOLS + (CURRENT_PROCESS_SYMBOL, UNWIND_LOOKUP, UNWIND_PC, UNWIND_CAPTURE, SLIST_INIT, MODULE_HANDLE_EX_W, CREATE_FILE2, DISABLE_THREAD_LIBRARY_CALLS_SCOPED) if key[1] in _KERNEL32_EXPORTS}


KNOWN_NATIVE_IMPORTS = frozenset(
    WIN32_SYMBOLS + FILE_SYMBOLS + (CREATE_FILE2, SLIST_INIT) + THREAD_SYMBOLS + FLS_SYMBOLS + TIME_SYMBOLS + XMEM_SYMBOLS + CRT_FOLDED_COMPARE + CRT_TEXT_CONVERT + CRT_CHECKED_STRINGS + CRT_WIDE_AND_BOUNDED + DYNAMIC_MODULE_SYMBOLS
    + VMEM_SYMBOLS + PHYSICAL_SYMBOLS + CRT_SYMBOLS + CRT_EXIT_SYMBOLS + CRT_PROCESS_EXIT + CRT_MATH_SYMBOLS + CRT_TRIG_SYMBOLS + CRT_LOG_REMAINDER_SYMBOLS + CRT_CTYPE_SYMBOLS + CRT_STRING_SYMBOLS + CRT_NARROW_STRING_SYMBOLS + CRT_DECOMPOSE_SYMBOLS + CRT_INTEGER_SYMBOLS + (CRT_STRNCAT,) + MODULE_SYMBOLS + MODULE_FILENAMES + SYNC_SYMBOLS + CONDITION_SYMBOLS + SRW_SYMBOLS + PROCESSOR_SYMBOLS + EXCEPTION_STARTUP_SYMBOLS + POINTER_SYMBOLS + CALENDAR_SYMBOLS + WIN32_CLOCK_SYMBOLS + PROCESS_SYMBOLS + (VMEM_QUERY_SYMBOL, CURRENT_PROCESS_SYMBOL, UNWIND_LOOKUP, UNWIND_PC, UNWIND_CAPTURE, WINMAIN_COMMAND_LINE)
) | NATIVE_ALIASES.keys() | {MODULE_HANDLE_EX_W, DISABLE_THREAD_LIBRARY_CALLS_SCOPED}
FIXTURE_ONLY_IMPORTS = frozenset({("xcrdapi.dll", "DStorageGetFactory")})
SCARLETT_SERIALIZER = ("d3d12_xs.dll", "D3D12SerializeVersionedRootSignature")
SCARLETT_DEVICE = ("d3d12_xs.dll", "D3D12XboxCreateDevice")
SCARLETT_VA = ("d3d12_xs.dll", "D3D12ConfigureVirtualMemoryX")
BOUNDED_NATIVE_IMPORTS = frozenset({SCARLETT_SERIALIZER, SCARLETT_DEVICE})


def win32_bindings(lookup, *, files=False, thread=False, xmem=False, vmem=False, crt=False, unwind=False,
                   modules=False, sync=False, unwind_snapshot=False, crt_cleanup=False, thread_lifecycle=False,
                   unhandled_filter=False, guest_worker=False):
    """Convert the native export IDs into named IAT targets."""
    bindings = {}
    groups = [(1, WIN32_SYMBOLS), (19, TIME_SYMBOLS), (29, (CURRENT_PROCESS_SYMBOL,)), (55, WIN32_CLOCK_SYMBOLS), (120, PROCESSOR_SYMBOLS), (123, POINTER_SYMBOLS), (152, CALENDAR_SYMBOLS), (159, EXCEPTION_STARTUP_SYMBOLS)]
    groups.append((198, (SLIST_INIT,)))
    if files:
        groups.extend(((7, FILE_SYMBOLS), (CREATE_FILE2_CALL, (CREATE_FILE2,))))
    if thread:
        groups.extend(((12, THREAD_SYMBOLS), (174, FLS_SYMBOLS)))
    if xmem:
        groups.extend(((22, XMEM_SYMBOLS), (26, PHYSICAL_SYMBOLS)))
    if vmem:
        groups.extend(((24, VMEM_SYMBOLS), (28, (VMEM_QUERY_SYMBOL,))))
    if crt:
        groups.extend(((30, CRT_SYMBOLS), (41, CRT_MATH_SYMBOLS), (57, PROCESS_SYMBOLS), (64, CRT_CTYPE_SYMBOLS), (84, CRT_EXIT_SYMBOLS), (128, CRT_TRIG_SYMBOLS), (143, CRT_LOG_REMAINDER_SYMBOLS), (157, CRT_PROCESS_EXIT), (161, CRT_STRING_SYMBOLS), (171, (WINMAIN_COMMAND_LINE,)), (178, CRT_NARROW_STRING_SYMBOLS), (183, CRT_DECOMPOSE_SYMBOLS), (187, (CRT_STRNCAT,)), (188, CRT_INTEGER_SYMBOLS)))
        groups.extend(((199, CRT_FOLDED_COMPARE), (202, CRT_TEXT_CONVERT),
                       (205, CRT_CHECKED_STRINGS), (209, CRT_WIDE_AND_BOUNDED)))
    if unwind:
        groups.extend(((37, (UNWIND_LOOKUP,)), (119, (UNWIND_PC,)), (172, (UNWIND_CAPTURE,))))
    if unwind_snapshot:
        groups.append((173, (UNWIND_VIRTUAL,)))
    if crt_cleanup:
        groups.append((224, (CRT_SCOPED_CEXIT,)))
    if thread_lifecycle:
        groups.append((225, (DISABLE_THREAD_LIBRARY_CALLS_SCOPED,)))
    if unhandled_filter:
        groups.append((226, (UNHANDLED_FILTER_SCOPED,)))
    if guest_worker:
        groups.append((227, (GUEST_WORKER,)))
    if modules:
        groups.extend(((38, MODULE_SYMBOLS), (213, MODULE_FILENAMES), (215, DYNAMIC_MODULE_SYMBOLS),
                       (222, (MODULE_HANDLE_EX_W,))))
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
