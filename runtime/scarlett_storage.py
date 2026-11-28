"""Host side of the Scarlett x64 flat-buffer storage request contract."""
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from struct import Struct

from .stream import MAX_REQUEST, StreamError, read_request

# Layout observed in the local VIctory DirectStorage implementation.
REQUEST = Struct("<QQQI4xQQIIQQ")
ZLIB = 1
S_OK = 0
E_PENDING = 0x8000000A
E_NOTIMPL = 0x80004001
E_INVALIDARG = 0x80070057
E_INVALIDDATA = 0x8007000D


@dataclass
class Completion:
    hresult: int = E_PENDING
    detail: str = ""


class StorageQueue:
    """Serialized submit backend. The loader supplies opaque source and buffer bindings."""

    def __init__(self, sources: dict[int, Path], buffers: dict[int, bytearray], capacity=4159):
        if capacity < 1:
            raise ValueError("Storage queue capacity must be positive")
        self.sources = sources
        self.buffers = buffers
        self.capacity = capacity
        self.commands = deque()
        self.first_error = None

    def enqueue_request(self, record: bytes):
        self._check_capacity()
        if len(record) != REQUEST.size:
            raise ValueError("Scarlett storage request must be 0x48 bytes")
        self.commands.append(REQUEST.unpack(record))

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
                result = self._read(command)
                if result[0] != S_OK and self.first_error is None:
                    self.first_error = result

    def _read(self, request):
        options, destination, page_offset, capacity, source, offset, size, intermediate, _, _ = request
        if options not in (0, ZLIB) or page_offset or intermediate:
            return E_NOTIMPL, "Unsupported storage flags or transforms"
        if not source or not destination or source not in self.sources or destination not in self.buffers:
            return E_INVALIDARG, "Unbound storage source or destination"
        target = self.buffers[destination]
        if capacity > min(len(target), MAX_REQUEST) or size > MAX_REQUEST:
            return E_INVALIDARG, "Storage request exceeds the destination or host limit"
        if not options and size > capacity:
            return E_INVALIDARG, "Raw request exceeds destination capacity"

        try:
            decoded = read_request(self.sources[source], offset, size, capacity if options else size,
                                   "zlib" if options else "raw")
        except StreamError as exc:
            return E_INVALIDDATA, str(exc)
        target[:len(decoded)] = decoded
        return S_OK, ""
