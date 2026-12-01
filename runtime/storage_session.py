"""Application-scoped DirectStorage COM objects backed by the read-only mount."""
import ctypes
from dataclasses import dataclass, field
import struct
from uuid import UUID

from .application_services import ApplicationServices, MAX_TRANSFER
from .fixture_pe import STORAGE_FACTORY_IMPORT
from .scarlett_storage import (Completion, E_INVALIDARG, E_INVALIDDATA, E_NOTIMPL, E_OUTOFMEMORY, E_PENDING,
                               REQUEST, StorageQueue, ZLIB)
from .stream import MAX_REQUEST, StreamError, gdeflate_size, inflate_gdeflate, require_gdeflate


OPERATIONS = range(280, 300)
CODEC_IMPORT = ("dstorage.dll", "DStorageCreateCompressionCodec")
FACTORY, FILE, QUEUE, STATUS, CODEC = range(5)
NAMES = ("IDStorageFactoryX2", "IDStorageFileX", "IDStorageQueueX1", "IDStorageStatusArrayX",
         "IDStorageCompressionCodec")
IIDS = tuple(UUID(iid).bytes_le for iid in (
    "62959d11-d45f-4884-a0a3-f7862ea243ae", "43704f9f-27c6-4a9f-8815-d16527894df4",
    "3c02cb0c-c050-4195-99a1-a1ce94ba33c5", "cd66d752-2786-44f7-9070-e2a6fdad3f1b",
    "84ef5121-9b43-4d03-b5c1-cc34606b262d",
))
IUnknown = UUID("00000000-0000-0000-c000-000000000046").bytes_le
DESC = struct.Struct("<QHb5xQQ")
E_NOINTERFACE, E_FAIL = 0x80004002, 0x80004005


class Unsupported(ValueError):
    pass


@dataclass
class Object:
    vtable: ctypes.c_void_p
    kind: int
    references: int = 1
    file: int = 0
    queue: StorageQueue | None = None
    reads: dict = field(default_factory=dict)
    results: list = field(default_factory=list)
    pending: set = field(default_factory=set)

    @property
    def address(self):
        return ctypes.addressof(self.vtable)


class StorageSession:
    def __init__(self, gateway, services, files):
        self.assets, self.report = services.assets, services.report
        self.readable, self.writable = services.readable, services.writable
        self.d3d12 = services.d3d12
        self.read_path = files.read_path
        self.objects = {}
        self.staging = 0
        self.failed = False
        method = gateway.riko_storage_method
        method.argtypes, method.restype = [ctypes.c_uint32, ctypes.c_size_t], ctypes.c_size_t
        self.tables = [(ctypes.c_void_p * length)(*(method(kind, slot) for slot in range(length)))
                       for kind, length in enumerate((11, 5, 13, 5, 6))]
        self.factory = Object(ctypes.c_void_p(ctypes.addressof(self.tables[FACTORY])), FACTORY, references=0)
        self.objects[self.factory.address] = self.factory

    def _read(self, address, length):
        return ApplicationServices._span(self.readable, address, length)

    def _out(self, address):
        output = ApplicationServices._span(self.writable, address, 8)
        struct.pack_into("<Q", output, 0, 0)
        return output

    def _get(self, address, kind=None):
        obj = self.objects.get(address)
        if obj is None or not obj.references or (kind is not None and obj.kind != kind):
            raise ValueError("Invalid or released DirectStorage object")
        return obj

    def _retire_read(self, obj, handle):
        obj.queue.sources.pop(handle, None)
        obj.queue.buffers.pop(handle, None)
        obj.reads.pop(handle, None)
        self.assets.close(handle)

    def _drop(self, obj):
        if obj.file:
            handle, obj.file = obj.file, 0
            self.assets.close(handle)
        if obj.queue is not None:
            for handle in tuple(obj.reads):
                self._retire_read(obj, handle)
            for status, index in obj.pending:
                self.objects[status].results[index].hresult = E_FAIL
            obj.pending.clear()
            obj.queue = None

    def close(self):
        for kind in (QUEUE, FILE):
            for obj in self.objects.values():
                if obj.kind == kind:
                    self._drop(obj)

    def _create(self, kind, output, **values):
        obj = Object(ctypes.c_void_p(ctypes.addressof(self.tables[kind])), kind, **values)
        self.objects[obj.address] = obj
        struct.pack_into("<Q", output, 0, obj.address)
        return 0

    def _factory_call(self, operation, args):
        if operation == 286:
            size, = args
            if size not in (0, *(n << 20 for n in (16, 20, 24, 28, 32))):
                raise ValueError("Unsupported DirectStorage staging size")
            if any(obj.file or obj.queue is not None for obj in self.objects.values()):
                return E_FAIL
            self.staging = size
            return 0
        before = args[:-2]
        iid, address = args[-2:]
        output = self._out(address)
        kind = {284: FILE, 285: STATUS, 287: QUEUE}[operation]
        if bytes(self._read(iid, 16)) != IIDS[kind]:
            return E_NOINTERFACE
        if len(self.objects) >= 128:
            return E_OUTOFMEMORY
        if operation == 284:
            return self._create(FILE, output, file=self.assets.open(self.read_path(before[0])))
        if operation == 285:
            count, _ = before
            if not 1 <= count <= 256:
                raise ValueError("Status-array capacity is outside the application limit")
            return self._create(STATUS, output, results=[Completion() for _ in range(count)])
        source, capacity, priority, _, options = DESC.unpack(self._read(before[0], DESC.size))
        if source or priority or options != 1:
            raise Unsupported("Only normal-priority FILE queues with auto-submit disabled are available")
        if not self.staging or not 2 <= capacity <= 256:
            raise ValueError("An explicit staging size and a capacity of 2 to 256 are required")
        return self._create(QUEUE, output, queue=StorageQueue({}, {}, capacity))

    def _request(self, obj, pointer):
        fields = list(REQUEST.unpack(self._read(pointer, REQUEST.size)))
        options, address, page, capacity, source, offset, size, intermediate, tag, _ = fields
        if options & ~ZLIB or page or intermediate:
            raise Unsupported("Only raw or RFC 1950 file-to-memory requests are available")
        file = self._get(source, FILE)
        if (not file.file or not 0 < size <= capacity <= min(self.staging, MAX_TRANSFER) or offset >= 1 << 63
                or (options & ZLIB and size == capacity)):
            raise ValueError("Invalid DirectStorage file, size, or offset")
        bound_write = None
        try:
            destination = ApplicationServices._span(self.writable, address, capacity)
        except ValueError:
            if self.d3d12 is None:
                raise
            bound_write = self.d3d12.bind_upload(address, capacity)
        handle = self.assets.duplicate(file.file)
        try:
            obj.queue.sources[handle] = self.assets.storage_source(handle)
            if bound_write is None:
                obj.queue.buffers[handle] = destination
            obj.reads[handle] = tag
            fields[1] = fields[4] = handle
            obj.queue.enqueue_request(REQUEST.pack(*fields), bound_write=bound_write)
        except BaseException:
            self._retire_read(obj, handle)
            raise

    def _queue_call(self, operation, obj, args):
        if operation == 289:
            self._request(obj, args[0])
        elif operation == 290:
            status, index = args
            markers = self._get(status, STATUS)
            key = status, index
            if index >= len(markers.results) or any(key in item.pending for item in self.objects.values()):
                raise ValueError("Invalid or already pending status index")
            markers.results[index] = obj.queue.enqueue_status()
            obj.pending.add(key)
        elif operation == 291:
            obj.queue.submit()
            self.report("directstorage_submitted", reads=len(obj.reads), markers=len(obj.pending))
            for handle in tuple(obj.reads):
                self._retire_read(obj, handle)
            obj.pending.clear()
        elif operation == 292:
            mask, tag = args
            obj.queue.cancel_requests_with_tag(mask, tag)
            for handle, value in tuple(obj.reads.items()):
                if value & mask == tag:
                    self._retire_read(obj, handle)
        return 0

    def _decompress(self, source, size, target, capacity, written):
        if not 0 < size <= MAX_REQUEST or not 0 < capacity <= MAX_REQUEST:
            raise ValueError("DirectStorage codec request exceeds the host limit")
        if written < target + capacity and target < written + 8:
            raise ValueError("DirectStorage codec output spans overlap")
        payload = bytes(self._read(source, size))
        destination = ApplicationServices._span(self.writable, target, capacity)
        count = self._out(written)
        try:
            decoded_size = gdeflate_size(payload)
            if decoded_size > capacity:
                return 0x8007007A  # HRESULT_FROM_WIN32(ERROR_INSUFFICIENT_BUFFER)
            data = inflate_gdeflate(payload, decoded_size)
        except StreamError as error:
            self.report("directstorage_error", operation=298, reason=str(error))
            return E_INVALIDDATA
        except MemoryError:
            return E_OUTOFMEMORY
        destination[:decoded_size] = data
        struct.pack_into("<Q", count, 0, decoded_size)
        self.report("directstorage_gdeflate_decoded", stored_bytes=size, decoded_bytes=decoded_size)
        return 0

    def invoke(self, operation, args):
        try:
            if operation == 297:
                format_id, threads, iid, address = args
                output = self._out(address)
                if format_id != 1 or threads not in (0, 1):
                    raise Unsupported("Only the synchronous GDeflate decoder is available")
                if bytes(self._read(iid, 16)) not in (IUnknown, IIDS[CODEC]):
                    return E_NOINTERFACE
                try:
                    require_gdeflate()
                except StreamError as error:
                    raise Unsupported(str(error)) from error
                if len(self.objects) >= 128:
                    return E_OUTOFMEMORY
                return self._create(CODEC, output)
            if operation in (280, 281):
                obj = self.factory if operation == 280 else self._get(args[0])
                iid, address = args[-2:]
                output = self._out(address)
                identity = bytes(self._read(iid, 16))
                if identity not in (IUnknown, IIDS[obj.kind]):
                    return E_NOINTERFACE
                obj.references += 1
                struct.pack_into("<Q", output, 0, obj.address)
                return 0
            obj = self._get(args[0])
            values = args[1:]
            if operation == 282:
                obj.references += 1
                return obj.references
            if operation == 283:
                obj.references -= 1
                if not obj.references:
                    self._drop(obj)
                return obj.references
            if 284 <= operation <= 287 and obj.kind == FACTORY:
                return self._factory_call(operation, values)
            if operation == 288 and obj.kind == FILE:
                self._drop(obj)
                return 0
            if 289 <= operation <= 292 and obj.kind == QUEUE:
                return self._queue_call(operation, obj, values)
            if operation in (293, 294) and obj.kind == STATUS and values[0] < len(obj.results):
                result = obj.results[values[0]].hresult
                return int(result != E_PENDING) if operation == 293 else result
            if operation == 295:
                self.report("directstorage_unavailable", interface=NAMES[obj.kind], slot=values[0])
                self.failed = True
                return 0
            if operation == 296 and obj.kind == FACTORY:
                self._out(values[2])
                raise Unsupported("CreateQueue requires automatic submission. Use CreateQueue1 with auto-submit disabled")
            if operation == 298 and obj.kind == CODEC:
                return self._decompress(*values)
            if operation == 299 and obj.kind == CODEC:
                self._out(values[-1])
                raise Unsupported("GDeflate compression is unavailable in the Win64 runtime")
            raise ValueError("Wrong DirectStorage interface or index")
        except (ValueError, OSError, BufferError) as error:
            self.report("directstorage_error", operation=operation, reason=str(error))
            if operation in (282, 283, 288, 289, 290, 291, 292, 295):
                self.failed = True
            if operation in (282, 283, 293):
                return 0
            if isinstance(error, Unsupported):
                return E_NOTIMPL
            if isinstance(error, FileNotFoundError):
                return 0x80070002
            return E_INVALIDARG if isinstance(error, ValueError) else E_FAIL
