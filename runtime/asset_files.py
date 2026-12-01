"""Read-only host asset handles for the guest Win32 file ABI."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import os
from pathlib import Path
import stat
from threading import Lock
from typing import BinaryIO

from .stream import MAX_REQUEST, read_file_at


class InvalidAssetHandle(ValueError):
    pass


@dataclass
class _OpenAsset:
    stream: BinaryIO
    handles: int = 1
    readers: int = 0
    io_lock: Lock = field(default_factory=Lock)


@dataclass
class _Cursor:
    asset: _OpenAsset
    offset: int = 0


class OpenAssetSource:
    """Positioned reads through a live read-only handle."""

    def __init__(self, assets, handle):
        self._assets = assets
        self._handle = handle

    def read_at(self, offset, size):
        if not 0 <= size <= MAX_REQUEST:
            raise ValueError("Asset read exceeds the host limit")
        try:
            with self._assets._read_lease(self._handle) as asset:
                if hasattr(os, "pread"):
                    return read_file_at(asset.stream, offset, size)
                # The fallback moves the stream's physical cursor.
                with asset.io_lock:
                    return read_file_at(asset.stream, offset, size)
        except InvalidAssetHandle as exc:
            raise OSError("Storage source handle was closed") from exc


class AssetFiles:
    def __init__(self, root, drive="D:", max_handles=4096):
        self.root = Path(root).resolve(strict=True)
        self.drive = drive.casefold()
        if not self.root.is_dir() or len(drive) != 2 or not drive[0].isascii() or not drive[0].isalpha() or drive[1] != ":":
            raise ValueError("Invalid read-only asset mount")
        if max_handles < 1:
            raise ValueError("Expected a positive asset handle limit")
        self.max_handles = max_handles
        self._files = {}
        self._open_streams = 0
        self._next_handle = 4
        self._lock = Lock()

    def _segments(self, guest_path):
        path = guest_path.replace("/", "\\")
        if path[:2].casefold() != self.drive or path[2:3] != "\\":
            raise ValueError("Path is outside the guest asset drive")
        components = path[3:].split("\\")
        if any(not c or c.endswith((".", " ")) or any(ch in '<>:"|?*\0' or ord(ch) < 32 for ch in c)
               for c in components):
            raise ValueError("Invalid asset path component")
        return components

    @staticmethod
    def _match(names, wanted):
        matches = [name for name in names if name.casefold() == wanted.casefold()]
        if len(matches) != 1:
            raise FileNotFoundError("Asset component missing or ambiguous")
        return matches[0]

    def _open_fd(self, components):
        if os.name == "posix":
            # Directory-relative opens prevent replacement with symlinks between lookup and open.
            dirs = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            directory = os.open(self.root, dirs)
            try:
                for component in components[:-1]:
                    name = self._match(os.listdir(directory), component)
                    child = os.open(name, dirs, dir_fd=directory)
                    os.close(directory)
                    directory = child
                name = self._match(os.listdir(directory), components[-1])
                return os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            finally:
                os.close(directory)

        path = self.root
        for component in components:
            path = path / self._match((entry.name for entry in path.iterdir()), component)
            flags = path.lstat()
            if stat.S_ISLNK(flags.st_mode) or getattr(flags, "st_file_attributes", 0) & 0x400:
                raise ValueError("Asset path contains a link or reparse point")
        if not path.resolve(strict=True).is_relative_to(self.root):
            raise ValueError("Path is outside the host asset root")
        return os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))

    def open(self, guest_path):
        components = self._segments(guest_path)
        with self._lock:
            if len(self._files) >= self.max_handles or self._open_streams >= self.max_handles:
                raise OSError("Asset handle limit reached")
            fd = self._open_fd(components)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ValueError("Asset is not a regular file")
                stream = os.fdopen(fd, "rb")
            except BaseException:
                os.close(fd)
                raise
            handle = self._register(_OpenAsset(stream))
            self._open_streams += 1
            return handle

    def _register(self, asset):
        handle = self._next_handle
        self._next_handle += 1
        self._files[handle] = _Cursor(asset)
        return handle

    @contextmanager
    def _cursor(self, handle):
        with self._lock:
            cursor = self._files.get(handle)
            if cursor is None:
                raise InvalidAssetHandle("Invalid asset handle")
            yield cursor

    @contextmanager
    def _read_lease(self, handle):
        with self._cursor(handle) as cursor:
            asset = cursor.asset
            asset.readers += 1
        try:
            yield asset
        finally:
            with self._lock:
                asset.readers -= 1
                self._close_unused(asset)

    def _close_unused(self, asset):
        if not asset.handles and not asset.readers:
            try:
                asset.stream.close()
            finally:
                self._open_streams -= 1

    def duplicate(self, handle):
        """Open a new logical reader of the exact file, even if its path changed."""
        with self._cursor(handle) as cursor:
            if len(self._files) >= self.max_handles:
                raise OSError("Asset handle limit reached")
            duplicate = self._register(cursor.asset)
            cursor.asset.handles += 1
            return duplicate

    def size(self, handle):
        with self._cursor(handle) as cursor:
            return os.fstat(cursor.asset.stream.fileno()).st_size

    def storage_source(self, handle):
        with self._cursor(handle):
            return OpenAssetSource(self, handle)

    def read(self, handle, size):
        if not 0 <= size <= MAX_REQUEST:
            raise ValueError("Asset read exceeds the host limit")
        with self._cursor(handle) as cursor:
            stream = cursor.asset.stream
            with cursor.asset.io_lock:
                stream.seek(cursor.offset)
                data = stream.read(size)
            cursor.offset += len(data)
            return data

    def seek(self, handle, offset, origin):
        with self._cursor(handle) as cursor:
            if origin == os.SEEK_CUR:
                offset += cursor.offset
            elif origin == os.SEEK_END:
                offset += os.fstat(cursor.asset.stream.fileno()).st_size
            elif origin != os.SEEK_SET:
                raise ValueError("Invalid asset seek origin")
            if not 0 <= offset <= (1 << 63) - 1:
                raise ValueError("Invalid asset file offset")
            cursor.offset = offset
            return offset

    def close(self, handle):
        with self._cursor(handle) as cursor:
            del self._files[handle]
            cursor.asset.handles -= 1
            self._close_unused(cursor.asset)

    def close_all(self):
        """Release all handles in this session after guest calls have stopped."""
        with self._lock:
            handles = tuple(self._files)
        first_error = None
        for handle in handles:
            try:
                self.close(handle)
            except OSError as error:
                if first_error is None:
                    first_error = error
        if first_error is not None:
            raise first_error
