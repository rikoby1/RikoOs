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

def win32_bindings(lookup, *, files=False):
    """Convert the native export IDs into named IAT targets."""
    bindings = {}
    symbols = WIN32_SYMBOLS + FILE_SYMBOLS if files else WIN32_SYMBOLS
    for index, key in enumerate(symbols, 1):
        address = lookup(index)
        if type(address) is not int or not 0 < address < 1 << 64:
            raise ValueError(f"Native runtime export missing: {key[1]}")
        bindings[key] = address
    return bindings
