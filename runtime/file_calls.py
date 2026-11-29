"""Bounded synchronous Win32 file call handlers for guest asset memory."""
import struct

from .asset_files import InvalidAssetHandle
from .stream import MAX_REQUEST

DUPLICATE_ASSET_CALL = 0x102
FILE_API = "api-ms-win-core-file-l1-1-0.dll"
HANDLE_API = "api-ms-win-core-handle-l1-1-0.dll"
INVALID_HANDLE = (1 << 64) - 1
GENERIC_READ = 0x80000000
FILE_SHARE_READ = 1
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80
FILE_FLAG_SEQUENTIAL_SCAN = 0x08000000

ERROR_FILE_NOT_FOUND = 2
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_HANDLE = 6
ERROR_NOT_SUPPORTED = 50
ERROR_INVALID_PARAMETER = 87


class FileCalls:
    def __init__(self, assets, memory, base, set_error, *, read_only=()):
        self.assets = assets
        self.memory = memoryview(memory)
        if self.memory.readonly or not self.memory.c_contiguous or self.memory.itemsize != 1:
            raise TypeError("Expected writable guest bytes")
        self.memory = self.memory.cast("B")
        self.base = base
        self.readable = [(base, self.memory.toreadonly())]
        for address, region in read_only:
            view = memoryview(region)
            if not address or not view.c_contiguous or view.itemsize != 1:
                raise TypeError("Expected a readable guest byte region")
            self.readable.append((address, view.cast("B").toreadonly()))
        self.set_error = set_error
        self.exports = {
            (FILE_API, "CreateFileW"): self.create_file,
            (FILE_API, "ReadFile"): self.read_file,
            (FILE_API, "GetFileSizeEx"): self.file_size,
            (FILE_API, "SetFilePointerEx"): self.seek,
            (HANDLE_API, "CloseHandle"): self.close,
        }

    def _span(self, address, size):
        offset = address - self.base
        if not address or not 0 <= offset <= len(self.memory) or not 0 <= size <= len(self.memory) - offset:
            raise ValueError("File call pointer is outside guest memory")
        return self.memory[offset:offset + size]

    def _path(self, address):
        for base, region in self.readable:
            offset = address - base
            if not address or not 0 <= offset <= len(region) - 2:
                continue
            length = min(len(region) - offset, 65536) & ~1
            data = region[offset:offset + length]
            for at in range(0, len(data), 2):
                if data[at] == data[at + 1] == 0:
                    return bytes(data[:at]).decode("utf-16-le")
            raise ValueError("Guest path has no terminator")
        raise ValueError("Guest path is outside readable memory")

    def _failure(self, exc):
        if isinstance(exc, InvalidAssetHandle):
            self.set_error(ERROR_INVALID_HANDLE)
        elif isinstance(exc, FileNotFoundError):
            self.set_error(ERROR_FILE_NOT_FOUND)
        elif isinstance(exc, OSError):
            self.set_error(ERROR_ACCESS_DENIED)
        else:
            self.set_error(ERROR_INVALID_PARAMETER)
        return 0

    def create_file(self, filename, access, share, security, disposition, flags, template):
        # Read-only assets use a single supported open contract.
        allowed_flags = FILE_ATTRIBUTE_NORMAL | FILE_FLAG_SEQUENTIAL_SCAN
        if access != GENERIC_READ or disposition != OPEN_EXISTING:
            self.set_error(ERROR_ACCESS_DENIED)
        elif share != FILE_SHARE_READ or security or template or flags & ~allowed_flags:
            self.set_error(ERROR_NOT_SUPPORTED)
        else:
            try:
                return self.assets.open(self._path(filename))
            except (ValueError, OSError) as exc:
                self._failure(exc)
        return INVALID_HANDLE

    def read_file(self, handle, buffer, count, completed, overlapped):
        if overlapped:
            self.set_error(ERROR_NOT_SUPPORTED)
            return 0
        try:
            actual = self._span(completed, 4)
            if not 0 <= count <= MAX_REQUEST or (count and completed < buffer + count and buffer < completed + 4):
                raise ValueError("Invalid or overlapping read output")
            output = self._span(buffer, count) if count else None
            struct.pack_into("<I", actual, 0, 0)
            data = self.assets.read(handle, count)
            if data:
                output[:len(data)] = data
            struct.pack_into("<I", actual, 0, len(data))
        except (ValueError, OSError) as exc:
            return self._failure(exc)
        return 1

    def file_size(self, handle, result):
        try:
            output = self._span(result, 8)
            struct.pack_into("<Q", output, 0, self.assets.size(handle))
        except (ValueError, OSError) as exc:
            return self._failure(exc)
        return 1

    def seek(self, handle, distance, result, origin):
        try:
            output = self._span(result, 8) if result else None
            offset = self.assets.seek(handle, distance, origin)
            if output is not None:
                struct.pack_into("<Q", output, 0, offset)
        except (ValueError, OSError) as exc:
            return self._failure(exc)
        return 1

    def duplicate_asset(self, handle):
        try:
            return self.assets.duplicate(handle)
        except (ValueError, OSError) as exc:
            self._failure(exc)
            return INVALID_HANDLE

    def close(self, handle):
        try:
            self.assets.close(handle)
        except (ValueError, OSError) as exc:
            return self._failure(exc)
        return 1
