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


def win32_bindings(lookup, *, files=False, thread=False, xmem=False, vmem=False):
    """Convert the native export IDs into named IAT targets."""
    bindings = {}
    groups = [(1, WIN32_SYMBOLS), (19, TIME_SYMBOLS), (29, (CURRENT_PROCESS_SYMBOL,))]
    if files:
        groups.append((7, FILE_SYMBOLS))
    if thread:
        groups.append((12, THREAD_SYMBOLS))
    if xmem:
        groups.extend(((22, XMEM_SYMBOLS), (26, PHYSICAL_SYMBOLS)))
    if vmem:
        groups.extend(((24, VMEM_SYMBOLS), (28, (VMEM_QUERY_SYMBOL,))))
    for start, symbols in groups:
        for index, key in enumerate(symbols, start):
            address = lookup(index)
            if type(address) is not int or not 0 < address < 1 << 64:
                raise ValueError(f"Native runtime export missing: {key[1]}")
            bindings[key] = address
    return bindings
