"""Host side of the Scarlett x64 flat-buffer storage request contract."""
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from struct import Struct

from .pages import PAGE_SIZE, PageMemory
from .stream import MAX_REQUEST, ReadAtSource, StreamError, read_request

# Layout observed in the local VIctory DirectStorage implementation.
REQUEST = Struct("<QQQI4xQQIIQQ")
ZLIB = 1
PAGE_DESTINATION = 1 << 21
S_OK = 0
E_PENDING = 0x8000000A
E_NOTIMPL = 0x80004001
E_INVALIDARG = 0x80070057
E_INVALIDDATA = 0x8007000D
E_OUTOFMEMORY = 0x8007000E


@dataclass
class Completion:
    hresult: int = E_PENDING
    detail: str = ""


@dataclass(frozen=True)
class PreparedRead:
    tag: int
    source_handle: int
    source: Path | ReadAtSource
    offset: int
    size: int
    decoded_size: int
    codec: str
    write: Callable[[bytes], None]


class StorageQueue:
    """Serialized submit backend. The loader supplies opaque source and buffer bindings."""

    def __init__(self, sources: dict[int, Path | ReadAtSource], buffers: dict[int, bytearray], capacity=4159,
                 pages: PageMemory | None = None):
        if capacity < 1:
            raise ValueError("Storage queue capacity must be positive")
        self.sources = sources
        self.buffers = buffers
        self.capacity = capacity
        self.pages = pages
        self.commands = deque()
        self.first_error = None

    def enqueue_request(self, record: bytes, *, bound_write=None):
        self._check_capacity()
        if len(record) != REQUEST.size:
            raise ValueError("Scarlett storage request must be 0x48 bytes")
        self.commands.append(self._prepare(REQUEST.unpack(record), bound_write))

    def cancel_requests_with_tag(self, mask, value):
        """Retire matching prepared reads that have not begun execution."""
        if any(type(item) is not int or not 0 <= item < 1 << 64 for item in (mask, value)):
            raise ValueError("Expected unsigned 64-bit cancellation mask and value")
        before = len(self.commands)
        self.commands = deque(command for command in self.commands
                              if not (isinstance(command, PreparedRead) and command.tag & mask == value))
        return before - len(self.commands)

    def enqueue_status(self):
        self._check_capacity()
        status = Completion()
        self.commands.append(status)
        return status

    def _check_capacity(self):
        if len(self.commands) >= self.capacity:
            raise BufferError("Storage queue is full; submit explicitly")

    def submit(self):
        while self.commands:
            command = self.commands.popleft()
            if isinstance(command, Completion):
                command.hresult, command.detail = self.first_error or (S_OK, "")
                self.first_error = None
            else:
                result = self._read(command) if isinstance(command, PreparedRead) else command
                if result[0] != S_OK and self.first_error is None:
                    self.first_error = result

    def _prepare(self, request, bound_write):
        options, destination, page_offset, capacity, source, offset, size, intermediate, tag, _ = request
        to_pages = bool(options & PAGE_DESTINATION)
        compressed = bool(options & ZLIB)
        if options & ~(ZLIB | PAGE_DESTINATION) or (page_offset and not to_pages) or intermediate:
            return E_NOTIMPL, "Unsupported storage flags or transforms"
        bound_source = self.sources.get(source)
        if not source or not destination or bound_source is None:
            return E_INVALIDARG, "Unbound storage source or destination"
        if capacity > MAX_REQUEST or size > MAX_REQUEST:
            return E_INVALIDARG, "Storage request exceeds the host limit"
        if not compressed and size > capacity:
            return E_INVALIDARG, "Raw request exceeds destination capacity"
        decoded_size = capacity if compressed else size

        if to_pages:
            if self.pages is None:
                return E_NOTIMPL, "Physical page registry is unavailable"
            try:
                write = self.pages.bind_write(destination, page_offset & (PAGE_SIZE - 1), decoded_size)
            except ValueError as exc:
                return E_INVALIDARG, str(exc)
        elif bound_write is not None:
            write = bound_write
        else:
            target = self.buffers.get(destination)
            if target is None:
                return E_INVALIDARG, "Unbound storage destination"
            try:
                view = memoryview(target).cast("B")
            except TypeError as exc:
                return E_INVALIDARG, str(exc)
            if view.readonly or capacity > len(view):
                return E_INVALIDARG, "Read-only or undersized storage destination"

            def write(data):
                if self.buffers.get(destination) is not target:
                    raise ValueError("Flat storage destination changed before completion")
                view[:len(data)] = data

        return PreparedRead(tag, source, bound_source, offset, size, decoded_size,
                            "zlib" if compressed else "raw", write)

    def _read(self, request):
        if self.sources.get(request.source_handle) is not request.source:
            return E_INVALIDARG, "Storage source changed before submit"
        try:
            decoded = read_request(request.source, request.offset, request.size, request.decoded_size, request.codec)
        except StreamError as exc:
            return E_INVALIDDATA, str(exc)
        except MemoryError as exc:
            return E_OUTOFMEMORY, str(exc)
        try:
            if self.sources.get(request.source_handle) is not request.source:
                raise ValueError("Storage source changed before completion")
            request.write(decoded)
        except MemoryError as exc:
            return E_OUTOFMEMORY, str(exc)
        except ValueError as exc:
            return E_INVALIDARG, str(exc)
        return S_OK, ""
