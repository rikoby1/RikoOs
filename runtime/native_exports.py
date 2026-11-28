"""Named prototype Win64 host exports available from the native fixture library."""

WIN32_SYMBOLS = (
    ("api-ms-win-core-processthreads-l1-1-0.dll", "GetCurrentProcessId"),
    ("api-ms-win-core-processthreads-l1-1-0.dll", "GetCurrentThreadId"),
    ("api-ms-win-core-errorhandling-l1-1-0.dll", "GetLastError"),
    ("api-ms-win-core-errorhandling-l1-1-0.dll", "SetLastError"),
    ("api-ms-win-core-profile-l1-1-0.dll", "QueryPerformanceFrequency"),
    ("api-ms-win-core-profile-l1-1-0.dll", "QueryPerformanceCounter"),
)


def win32_bindings(lookup):
    """Convert the native export IDs into named IAT targets."""
    bindings = {}
    for index, key in enumerate(WIN32_SYMBOLS, 1):
        address = lookup(index)
        if type(address) is not int or not 0 < address < 1 << 64:
            raise ValueError(f"Native runtime export missing: {key[1]}")
        bindings[key] = address
    return bindings
