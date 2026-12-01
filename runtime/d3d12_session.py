"""A bounded D3D12 COM profile backed by native Vulkan allocations."""
from collections import deque
import ctypes as C
from dataclasses import dataclass, field
import math
import struct
import subprocess
import sys
from threading import Condition, RLock
from time import monotonic_ns
from uuid import UUID

from .d3d12_shader import DrawBindings, ShaderUnsupported, compile_stage, pipeline_inputs, root_layout, serialize_root
from .native_exports import SCARLETT_DEVICE, SCARLETT_SERIALIZER, SCARLETT_VA
from .vulkan_session import VulkanSession

D3D12_CREATE = ("d3d12.dll", "D3D12CreateDevice")
DXGI_EXPORTS = {("dxgi.dll", "CreateDXGIFactory2"): 300,
                ("user32.dll", "CreateWindowExW"): 309, ("user32.dll", "DestroyWindow"): 310}
EVENT_EXPORTS = dict(zip(("CreateEventW", "WaitForSingleObject", "ResetEvent", "CloseHandle"), range(325, 329)))
EVENT_BASE = 0x30000000
WAIT_TIMEOUT = 0x102
INFINITE = 0xffffffff
D3D12_OPERATIONS = dict(enumerate((
    "D3D12CreateDevice", "QueryInterface", "AddRef", "Release", "GetNodeCount", "CreateCommandQueue",
    "CreateCommittedResource", "Map", "Unmap", "GetDesc", "GetDevice", "GetHeapProperties", "Unsupported",
    "CreateCommandAllocator", "CreateCommandList", "Close", "ResetCommandList", "CopyBufferRegion",
    "ExecuteCommandLists", "ResetCommandAllocator", "CreateFence", "QueueSignal", "GetCompletedValue",
    "FenceSignal", "SetEventOnCompletion", "QueueWait", "GetDeviceRemovedReason", "GetType",
    "CreateDescriptorHeap", "GetDescriptorHandleIncrementSize", "GetCPUDescriptorHandleForHeapStart",
    "CreateRenderTargetView", "ClearRenderTargetView", "ResourceBarrier", "CopyTextureRegion",
), 240))
D3D12_OPERATIONS.update(enumerate(("CreateDXGIFactory2", "CreateSwapChainForHwnd", "Present", "GetBuffer",
                                   "GetCurrentBackBufferIndex", "GetLastPresentCount", "GetHwnd", "GetDesc1",
                                   "GetSwapChainDevice", "CreateWindowExW", "DestroyWindow"), 300))
D3D12_OPERATIONS.update(enumerate(("CreateRootSignature", "CreateGraphicsPipelineState", "SetGraphicsRootSignature",
                                   "SetPipelineState", "SetGraphicsRoot32BitConstants", "OMSetRenderTargets",
                                   "IASetPrimitiveTopology", "RSSetViewports", "RSSetScissorRects", "DrawInstanced"), 311))
D3D12_OPERATIONS.update({321: "GetGPUDescriptorHandleForHeapStart", 322: "SetDescriptorHeaps",
                         323: "CreateShaderResourceView", 324: "CreateSampler", 329: "SetGraphicsRootDescriptorTable",
                         330: SCARLETT_SERIALIZER[1], 331: SCARLETT_DEVICE[1], 332: SCARLETT_VA[1],
                         333: "GetBufferPointer", 334: "GetBufferSize"})
DEVICE, QUEUE, RESOURCE, ALLOCATOR, COMMAND_LIST, FENCE, DESCRIPTOR_HEAP, FACTORY, SWAPCHAIN, ROOT, PIPELINE, BLOB = range(12)
KINDS = ("ID3D12Device", "ID3D12CommandQueue", "ID3D12Resource", "ID3D12CommandAllocator",
         "ID3D12GraphicsCommandList", "ID3D12Fence", "ID3D12DescriptorHeap", "IDXGIFactory2", "IDXGISwapChain3",
         "ID3D12RootSignature", "ID3D12PipelineState", "ID3DBlob")
IID = tuple(UUID(value).bytes_le for value in (
    "189819f1-1db6-4b57-be54-1821339b85f7",
    "0ec870a6-5d7e-4c22-8cfc-5baae07616ed",
    "696442be-a72e-4059-bc79-5b5c98040fad",
    "6102dee4-af59-4b09-b999-b44d73f09b24",
    "5b160d0f-ac1b-4185-8ba8-b3ae42a5a455",
    "0a753dcf-c4d8-4b91-adf6-be5a60d95a76",
    "8efb471d-616c-4f49-90f7-127bb763fa51",
    "50c83a1c-e072-4c48-87b0-3630fa36a6d0",
    "94d99bdb-f1f8-4ab0-b236-7da0170edab1",
    "c54a6b66-72df-4ee8-8be5-a946a1429214",
    "765a30f3-f624-4c6f-a828-ace948622445", "8ba5fb08-5195-40e2-ac58-0d989c3a0102",
))
DXGI_INTERFACES = {
    FACTORY: {UUID(value).bytes_le for value in ("aec22fb8-76f3-4639-9be0-28eb43a67a2e",
                                                "7b7166ec-21c7-44ae-b21a-c9ae321ae369",
                                                "770aae78-f26f-4dba-a829-253c83d1b387")},
    SWAPCHAIN: {UUID(value).bytes_le for value in ("aec22fb8-76f3-4639-9be0-28eb43a67a2e",
                                                  "3d3e0379-f9de-4d58-bb6c-18d62992f1a6",
                                                  "310d36a0-d2e7-4c0a-aa04-6a9d23b8886a",
                                                  "790a45f7-0d42-4876-983a-0a55cfe6f4aa",
                                                  "a8be2ac4-199f-4946-b331-79599fb98de7")},
}
BASE_LIST = UUID("7116d91c-e7e4-47ce-b8c6-ec8168f437e5").bytes_le
UNKNOWN, OBJECT, CHILD, PAGEABLE = (UUID(value).bytes_le for value in (
    "00000000-0000-0000-c000-000000000046", "c4fec28f-7966-4e95-9f94-f431cb56c3b8",
    "905db94b-a00c-4140-9df5-2b64ca9ea357", "63ee58fb-1268-4835-86da-f008ce62f0d6",
))
E_NOTIMPL, E_NOINTERFACE, E_INVALIDARG = 0x80004001, 0x80004002, 0x80070057
E_FAIL, E_OUTOFMEMORY = 0x80004005, 0x8007000e
BYTE_LIMIT = 64 * 1024 * 1024
QUEUE_DESC = struct.Struct("<IiII")
HEAP_DESC = struct.Struct("<5I")
RESOURCE_DESC = struct.Struct("<I4xQQIHH5I4x")
DEVICE_REMOVED = 0x887a0005
MAX_COMMANDS = 1024
MAX_PENDING_SIGNALS = 128
RENDER_TARGET, COPY_SOURCE, COPY_DEST = 4, 0x800, 0x400
PIXEL_SHADER_RESOURCE = 0x80
PRESENT = 0
CBV_SRV_UAV, SAMPLER, RTV, RGBA8 = 0, 1, 2, 28
GPU_DESCRIPTOR_BASE = 1 << 48
TRANSITION = struct.Struct("<IIQIII4x")
COPY_LOCATION = struct.Struct("<QI4xQ5I4x")
SWAPCHAIN_DESC = struct.Struct("<12I")
INVALID_CALL = 0x887a0001
SCARLETT_DEVICE_VERSION = 0x00020004


class ScarlettDeviceHeader(C.Structure):
    _fields_ = [("table", C.c_void_p), ("flags", C.c_uint32), ("references", C.c_uint32),
                ("null_cb", C.c_uint64), ("out_of_line", C.c_uint32 * 16)]


class VulkanCommand(C.Structure):
    _fields_ = [("kind", C.c_uint32), ("destination", C.c_void_p), ("destination_offset", C.c_uint64),
                ("source", C.c_void_p), ("source_offset", C.c_uint64), ("size", C.c_uint64),
                ("color", C.c_float * 4), ("viewport", C.c_float * 6), ("scissor", C.c_int32 * 4),
                ("constants", C.c_uint32 * 32), ("sampled_image", C.c_void_p)]


class Unsupported(ValueError):
    pass


class VulkanFailure(RuntimeError):
    def __init__(self, result):
        super().__init__(f"Vulkan returned {result}")
        self.status = E_OUTOFMEMORY if result in (-1, -2) else E_FAIL


class VulkanBackend:
    def __init__(self):
        from graphics.check import build
        renderer = build(stdout=sys.stderr)
        name = "riko_d3d12.dll" if sys.platform == "win32" else "libriko_d3d12.so"
        library = C.CDLL(str(renderer.with_name(name)))
        error = C.POINTER(C.c_int32)
        pointer = C.c_void_p
        signatures = {
            "device_create": ([C.c_uint32, C.c_uint32, error], pointer), "device_destroy": ([pointer], None),
            "buffer_create": ([pointer, C.c_uint64, C.c_uint64, C.POINTER(C.c_uint64), error], pointer),
            "buffer_map": ([pointer, error], pointer), "buffer_unmap": ([pointer], None),
            "buffer_destroy": ([pointer], None),
            "image_create": ([pointer, C.c_uint32, C.c_uint32, C.c_uint64, C.POINTER(C.c_uint64), error], pointer),
            "image_destroy": ([pointer], None),
            "submit_commands": ([pointer, C.POINTER(VulkanCommand), C.c_uint32], C.c_int32),
            "window_create": ([C.c_uint32, C.c_uint32, error], pointer), "window_destroy": ([pointer], None),
            "swapchain_create": ([pointer, pointer, C.c_uint32, C.c_uint32, C.c_uint32, error], pointer),
            "swapchain_destroy": ([pointer], None),
            "swapchain_present": ([pointer, pointer], C.c_int32),
            "signal_create": ([pointer, error], pointer),
            "signal_wait": ([pointer, C.c_uint64], C.c_int32),
            "signal_destroy": ([pointer], None),
            "pipeline_create": ([pointer, pointer, C.c_uint32, pointer, C.c_uint32, C.c_uint32, error], pointer),
            "sampled_pipeline_create": ([pointer, pointer, C.c_uint32, pointer, C.c_uint32, C.c_uint32, error], pointer),
            "pipeline_destroy": ([pointer], None),
        }
        self.library = library
        for name, (parameters, result) in signatures.items():
            function = getattr(library, f"riko_d3d_{name}")
            function.argtypes, function.restype = parameters, result
            setattr(self, name, function)

    @staticmethod
    def checked(operation, *args):
        status = C.c_int32()
        pointer = operation(*args, C.byref(status))
        if not pointer or status.value:
            raise VulkanFailure(status.value)
        return pointer


@dataclass
class _Object:
    slot: C.c_void_p | ScarlettDeviceHeader
    kind: int
    owner: int
    native: int = 0
    desc: bytes = b""
    heap: bytes = b""
    usage: int = 0
    size: int = 0
    references: int = 1
    maps: int = 0
    map_address: int = 0
    map_generation: int = 0
    busy: bool = False
    allocator: int = 0
    generation: int = 0
    commands: list = field(default_factory=list)
    error: int = 0
    completed: int = 0
    signals: deque = field(default_factory=deque)
    extent: tuple = ()
    state: int = 0
    initialized: bool = False
    descriptors: list = field(default_factory=list)
    descriptor_base: int = 0
    window: int = 0
    back_buffers: tuple = ()
    present_count: int = 0
    back_buffer: bool = False
    draw: DrawBindings | None = None
    dwords: int = 0
    uses_vertex_id: bool = False
    zero_first_vertex: bool = False
    root_tables: tuple = ()
    payload: C.Array | None = None

    @property
    def address(self):
        return C.addressof(self.slot)


@dataclass
class FenceEvent:
    manual: bool
    signaled: bool
    fence: int = 0
    threshold: int = 0


class D3D12Session:
    def __init__(self, gateway, adapter, readable, writable, report, *, dxgi=False, dxil_spirv=None):
        self.adapter = adapter
        self.readable, self.writable = readable, writable
        self.report = report
        self.lock = RLock()
        self.event_changed = Condition(self.lock)
        self.dxgi = dxgi
        self.dxil_spirv = dxil_spirv
        self.windows = {}
        self.next_window = 0x20000000
        self.events = {}
        self.next_event = EVENT_BASE
        self.backend = None
        self.objects = {}
        self.used = 0
        self.failed = False
        method = gateway.riko_d3d12_method
        method.argtypes, method.restype = [C.c_uint32, C.c_size_t], C.c_size_t
        self.tables = [
            (C.c_void_p * size)(*(method(kind, slot) for slot in range(size)))
            for kind, size in enumerate((44, 19, 15, 9, 60, 11, 11, 25, 40, 8, 9, 5))
        ]
        self.scarlett_table = (C.c_void_p * 160)(*(method(12, slot) for slot in range(160)))

    def _read(self, address, count):
        return VulkanSession._span(self.readable, address, count)

    def _read_root_blob(self, address, count):
        for obj in self.objects.values():
            if obj.payload is not None:
                offset = address - C.addressof(obj.payload)
                if 0 <= offset < len(obj.payload) and 0 <= count <= len(obj.payload) - offset:
                    return memoryview(obj.payload).cast("B")[offset:offset + count]
        return self._read(address, count)

    def _write(self, address, count):
        return VulkanSession._span(self.writable, address, count)

    def _output(self, address):
        output = self._write(address, 8)
        struct.pack_into("<Q", output, 0, 0)
        return output

    def _get(self, pointer, kind=None):
        obj = self.objects.get(pointer)
        if obj is None or not obj.references or (kind is not None and obj.kind != kind):
            raise ValueError("Invalid or released D3D12 interface")
        return obj

    def _iid(self, address, kind):
        iid = bytes(self._read(address, 16))
        if kind in DXGI_INTERFACES:
            return iid in (UNKNOWN, IID[kind]) or iid in DXGI_INTERFACES[kind]
        if kind == BLOB:
            return iid in (UNKNOWN, IID[BLOB])
        interfaces = {UNKNOWN, OBJECT, IID[kind]}
        if kind != DEVICE:
            interfaces.add(CHILD)
        if kind in (QUEUE, RESOURCE, ALLOCATOR, FENCE, DESCRIPTOR_HEAP, PIPELINE):
            interfaces.add(PAGEABLE)
        if kind == COMMAND_LIST:
            interfaces.add(BASE_LIST)
        return iid in interfaces

    def _limit(self):
        if len(self.objects) >= 128:
            raise VulkanFailure(-1)

    @staticmethod
    def _retain(obj):
        obj.references += 1
        if isinstance(obj.slot, ScarlettDeviceHeader):
            obj.slot.references = obj.references
        return obj.references

    def _insert(self, output, kind, owner=0, *, slot=None, **fields):
        if slot is None:
            slot = C.c_void_p(C.addressof(self.tables[kind]))
        obj = _Object(slot, kind, owner, **fields)
        pointer = C.addressof(obj.slot)
        self.objects[pointer] = obj
        if owner:
            self._retain(self._get(owner))
        struct.pack_into("<Q", output, 0, pointer)
        return 0

    def _release(self, pointer):
        obj = self._get(pointer)
        obj.references -= 1
        if isinstance(obj.slot, ScarlettDeviceHeader):
            obj.slot.references = obj.references
        if obj.references:
            return obj.references
        if obj.kind == RESOURCE:
            destroy = self.backend.image_destroy if obj.extent else self.backend.buffer_destroy
            destroy(obj.native)
            self.used -= obj.usage
        elif obj.kind == DEVICE:
            self.backend.device_destroy(obj.native)
        elif obj.kind == SWAPCHAIN:
            self.backend.swapchain_destroy(obj.native)
            for handle in obj.back_buffers:
                self._release(handle)
        elif obj.kind == FENCE:
            while obj.signals:
                self.backend.signal_destroy(obj.signals.popleft()[0])
        elif obj.kind == PIPELINE:
            self.backend.pipeline_destroy(obj.native)
        elif obj.kind == BLOB:
            obj.payload = None
        elif obj.kind == COMMAND_LIST and obj.busy:
            allocator = self.objects.get(obj.allocator)
            if allocator is not None:
                allocator.busy = False
        obj.commands.clear()
        if obj.owner:
            self._release(obj.owner)
        return 0

    def close(self):
        with self.lock:
            for token in tuple(self.events):
                self._forget_event(token)
            for kind in (SWAPCHAIN, FACTORY, COMMAND_LIST, PIPELINE, ROOT, ALLOCATOR, FENCE, DESCRIPTOR_HEAP, RESOURCE,
                         QUEUE, DEVICE, BLOB):
                for address, obj in self.objects.items():
                    if obj.kind == kind and obj.references:
                        obj.references = 1
                        self._release(address)
            for window, _, _ in self.windows.values():
                self.backend.window_destroy(window)
            self.windows.clear()

    def _serialize_root(self, description, out, error):
        if error and abs(error - out) < 8:
            raise ValueError("Root-signature outputs overlap")
        output = self._write(out, 8)
        error_output = self._write(error, 8) if error else None
        struct.pack_into("<Q", output, 0, 0)
        if error_output is not None:
            struct.pack_into("<Q", error_output, 0, 0)
        self._limit()
        try:
            data = serialize_root(self._read, description)
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as failure:
            if error_output is not None:
                message = str(failure).encode("utf-8")[:1000] + b"\0"
                self._insert(error_output, BLOB, payload=C.create_string_buffer(message, len(message)))
            raise
        self.report("d3d12_root_serialized", version=struct.unpack_from("<I", self._read(description, 4))[0])
        return self._insert(output, BLOB, payload=C.create_string_buffer(data, len(data)))

    def _device(self, adapter, level, iid, out):
        if not out:
            raise Unsupported("Feature-level-only probes require complete D3D12 capability reporting")
        output = self._output(out)
        if not self._iid(iid, DEVICE):
            return E_NOINTERFACE
        if adapter or level != 0xb000:
            raise Unsupported("Only the configured Vulkan adapter and 11_0 startup selector are available")
        return self._create_device(output)

    def _scarlett_device(self, adapter, parameters, iid, out):
        output = self._output(out)
        if bytes(self._read(iid, 16)) != IID[DEVICE]:
            return E_NOINTERFACE
        revision, *configuration = struct.unpack("<8I", self._read(parameters, 32))
        if adapter or revision != SCARLETT_DEVICE_VERSION or any(configuration):
            raise Unsupported("Only the base Scarlett 2.4 device with default startup parameters is supported")
        slot = ScarlettDeviceHeader(C.addressof(self.scarlett_table), 0, 1, 0, (C.c_uint32 * 16)(1))
        return self._create_device(output, slot=slot)

    def _create_device(self, output, *, slot=None):
        self._limit()
        if self.backend is None:
            self.backend = VulkanBackend()
        native = self.backend.checked(self.backend.device_create, self.adapter, self.dxgi)
        self.report("d3d12_device_created", adapter=self.adapter, backend="vulkan",
                    abi="scarlett" if slot is not None else "desktop")
        return self._insert(output, DEVICE, slot=slot, native=native)

    def _queue(self, owner, desc, iid, out):
        output = self._output(out)
        self._get(owner, DEVICE)
        values = bytes(self._read(desc, QUEUE_DESC.size))
        if not self._iid(iid, QUEUE):
            return E_NOINTERFACE
        queue_type, priority, flags, mask = QUEUE_DESC.unpack(values)
        if queue_type or priority or flags or mask not in (0, 1):
            raise Unsupported("Only normal-priority DIRECT queues on the graphics family are available")
        self._limit()
        self.report("d3d12_queue_created", kind="direct", backend="vulkan")
        return self._insert(output, QUEUE, owner, desc=values)

    def _resource(self, owner, heap, flags, desc, state, clear, iid, out):
        output = self._output(out)
        device = self._get(owner, DEVICE)
        layout, properties = bytes(self._read(desc, RESOURCE_DESC.size)), bytes(self._read(heap, HEAP_DESC.size))
        if not self._iid(iid, RESOURCE):
            return E_NOINTERFACE
        kind, align, width, height, depth, levels, fmt, samples, quality, order, resource_flags = RESOURCE_DESC.unpack(layout)
        mem_type, cpu, pool, creation, visible = HEAP_DESC.unpack(properties)
        if ((cpu, pool) != (0, 0) or creation not in (0, 1) or visible not in (0, 1) or flags or clear):
            raise Unsupported("Only default heap properties and no optimized clear value are available")
        if ((kind, align, depth, levels, fmt, samples, quality, order, mem_type)
                == (3, 0, 1, 1, RGBA8, 1, 0, 0, 1)
                and (resource_flags, state) in ((1, RENDER_TARGET), (0, COPY_DEST))):
            if not 1 <= width <= 2048 or not 1 <= height <= 2048:
                raise ValueError("Texture extent is outside the supported range")
            return self._create_image(output, owner, width, height, layout, properties, state)
        if ((kind, align, height, depth, levels, fmt, samples, quality, order, resource_flags)
                != (1, 0, 1, 1, 1, 0, 1, 0, 1, 0)
                or (mem_type, state) not in ((2, 0xac3), (3, 0x400))):
            raise Unsupported("Resource format, heap, state or layout is outside the supported profile")
        if not 0 < width <= BYTE_LIMIT - self.used:
            raise VulkanFailure(-2)
        self._limit()
        usage = C.c_uint64()
        native = self.backend.checked(self.backend.buffer_create, device.native, width, BYTE_LIMIT - self.used, C.byref(usage))
        self.used += usage.value
        self.report("d3d12_buffer_created", size=width, allocation_bytes=usage.value)
        return self._insert(output, RESOURCE, owner, native=native, desc=layout,
                            heap=properties, size=width, usage=usage.value)

    def _create_image(self, output, owner, width, height, layout, properties, state, *, back_buffer=False):
        self._limit()
        device = self._get(owner, DEVICE)
        usage = C.c_uint64()
        native = self.backend.checked(self.backend.image_create, device.native, width, height,
                                      BYTE_LIMIT - self.used, C.byref(usage))
        self.used += usage.value
        self.report("d3d12_texture_created", width=width, height=height, allocation_bytes=usage.value)
        return self._insert(output, RESOURCE, owner, native=native, desc=layout, heap=properties,
                            usage=usage.value, extent=(width, height), state=state, back_buffer=back_buffer)

    def _create_swapchain(self, queue_handle, window, desc, fullscreen, restrict, out):
        output = self._output(out)
        queue = self._get(queue_handle, QUEUE)
        device = self._get(queue.owner, DEVICE)
        if device.error:
            return DEVICE_REMOVED
        if window not in self.windows or any(chain.references and chain.kind == SWAPCHAIN and chain.window == window
                                             for chain in self.objects.values()):
            return INVALID_CALL
        native_window, current_width, current_height = self.windows[window]
        values = SWAPCHAIN_DESC.unpack(self._read(desc, SWAPCHAIN_DESC.size))
        width, height, fmt, stereo, samples, quality, usage, count, scaling, effect, alpha, flags = values
        width, height = width or current_width, height or current_height
        if not 1 <= width <= 2048 or not 1 <= height <= 2048 or not 2 <= count <= 4:
            return INVALID_CALL
        if ((fmt, stereo, samples, quality, usage, scaling, effect, flags)
                != (RGBA8, 0, 1, 0, 0x20, 0, 4, 0) or alpha not in (0, 3) or fullscreen or restrict):
            raise Unsupported("Only windowed RGBA8 flip-discard swapchains with stretch scaling are available")
        if len(self.objects) + count + 1 > 128:
            raise VulkanFailure(-1)
        native = self.backend.checked(self.backend.swapchain_create, device.native, native_window, width, height, count)
        try:
            buffers = []
            resource = RESOURCE_DESC.pack(3, 0, width, height, 1, 1, RGBA8, 1, 0, 0, 1)
            properties = HEAP_DESC.pack(1, 0, 0, 1, 1)
            desc_bytes = SWAPCHAIN_DESC.pack(width, height, *values[2:])
            for _ in range(count):
                address = bytearray(8)
                self._create_image(address, queue.owner, width, height, resource, properties, PRESENT, back_buffer=True)
                buffers.append(struct.unpack("<Q", address)[0])
            self.report("dxgi_swapchain_created", width=width, height=height, back_buffers=count)
            return self._insert(output, SWAPCHAIN, queue_handle, native=native, desc=desc_bytes,
                                window=window, back_buffers=tuple(buffers), extent=(width, height))
        except BaseException:
            for handle in buffers:
                self._release(handle)
            self.backend.swapchain_destroy(native)
            raise

    def _dxgi(self, operation, args):
        if not self.dxgi:
            raise Unsupported("The DXGI application profile is disabled")
        if operation == 300:
            flags, iid, address = args
            output = self._output(address)
            if flags:
                raise Unsupported("DXGI factory flags are unavailable")
            return self._child(0, FACTORY, iid, output)
        if operation == 309:
            ex, class_name, title, style, x, y, width, height, parent, menu, instance, param = args
            if (ex or title or parent or menu or instance or param or style != 0x10c80000
                    or (x, y) != (0x80000000, 0x80000000) or not 1 <= width <= 2048 or not 1 <= height <= 2048
                    or self._read(class_name, 14).tobytes() != "STATIC\0".encode("utf-16-le")):
                raise Unsupported("Only a visible standalone STATIC window of bounded size is available")
            if self.next_window >= 0x20000010:
                raise VulkanFailure(-1)
            if self.backend is None:
                self.backend = VulkanBackend()
            native = self.backend.checked(self.backend.window_create, width, height)
            token = self.next_window
            self.next_window += 1
            self.windows[token] = native, width, height
            return token
        if operation == 310:
            window, = args
            if window not in self.windows or any(chain.references and chain.kind == SWAPCHAIN and chain.window == window
                                                 for chain in self.objects.values()):
                raise ValueError("Invalid window or live DXGI swapchain")
            self.backend.window_destroy(self.windows.pop(window)[0])
            return 1
        obj = self._get(args[0], FACTORY if operation == 301 else SWAPCHAIN)
        if operation == 301:
            return self._create_swapchain(*args[1:])
        if operation == 302:
            interval, flags = args[1:]
            if interval != 1 or flags:
                raise Unsupported("Only DXGI Present with sync interval 1 and zero flags is available")
            if obj.error:
                return obj.error
            index = obj.present_count % len(obj.back_buffers)
            resource = self._get(obj.back_buffers[index], RESOURCE)
            if resource.state != PRESENT or not resource.initialized:
                return INVALID_CALL
            result = self.backend.swapchain_present(obj.native, resource.native)
            if result:
                obj.error = DEVICE_REMOVED if result == -4 else E_FAIL
                raise VulkanFailure(result)
            obj.present_count += 1
            self.report("dxgi_presented", index=index, count=obj.present_count, backend="vulkan")
        elif operation in (303, 308):
            if operation == 303:
                index, iid, address = args[1:]
                output = self._output(address)
                if index >= len(obj.back_buffers):
                    return INVALID_CALL
                target = self._get(obj.back_buffers[index], RESOURCE)
            else:
                iid, address = args[1:]
                output = self._output(address)
                target = self._get(self._get(obj.owner, QUEUE).owner, DEVICE)
            if not self._iid(iid, target.kind):
                return E_NOINTERFACE
            target.references += 1
            struct.pack_into("<Q", output, 0, target.address)
        elif operation == 304:
            return obj.present_count % len(obj.back_buffers)
        elif operation == 305:
            struct.pack_into("<I", self._write(args[1], 4), 0, obj.present_count & 0xffffffff)
        elif operation == 306:
            struct.pack_into("<Q", self._write(args[1], 8), 0, obj.window)
        elif operation == 307:
            self._write(args[1], len(obj.desc))[:] = obj.desc
        return 0

    def _range(self, obj, subresource, pointer):
        if obj.extent:
            raise Unsupported("Device-local textures cannot be mapped")
        if subresource:
            raise ValueError("Buffer subresource must be zero")
        if pointer:
            first, end = struct.unpack("<QQ", self._read(pointer, 16))
            if not first <= end <= obj.size:
                raise ValueError("D3D12 range exceeds the buffer")

    def snapshot_rgba(self, pointer, width, height, offset):
        with self.lock:
            obj = self._get(pointer, RESOURCE)
            size = width * height * 4
            if (obj.extent or obj.maps or not 1 <= width <= 2048 or not 1 <= height <= 2048
                    or not 0 <= offset <= obj.size - size):
                raise ValueError("RGBA presentation requires an unmapped buffer and an in-range image")
            address = self.backend.checked(self.backend.buffer_map, obj.native)
            try:
                return C.string_at(address + offset, size)
            finally:
                self.backend.buffer_unmap(obj.native)

    def bind_upload(self, address, size):
        with self.lock:
            resource = next((obj for obj in self.objects.values()
                             if obj.kind == RESOURCE and obj.references and obj.maps
                             and struct.unpack_from("<I", obj.heap)[0] == 2
                             and 0 <= address - obj.map_address <= obj.size - size), None)
            if resource is None:
                raise ValueError("Storage destination is outside live Vulkan upload mappings")
            generation = resource.map_generation

        def write(payload):
            with self.lock:
                if not resource.references or not resource.maps or resource.map_generation != generation:
                    raise ValueError("Vulkan upload mapping expired before storage completion")
                if len(payload) > size:
                    raise ValueError("Decoded payload exceeds the upload mapping")
                C.memmove(address, payload, len(payload))

        return write

    def _child(self, owner, kind, iid, output, **values):
        if not self._iid(iid, kind):
            return E_NOINTERFACE
        self._limit()
        return self._insert(output, kind, owner, **values)

    def _owned(self, handle, kind, owner):
        obj = self._get(handle, kind)
        if obj.owner != owner:
            raise ValueError("D3D12 object belongs to another device")
        return obj

    def _start_list(self, owner, allocator_handle, pso):
        if pso:
            raise Unsupported("Command lists with an initial pipeline state are unavailable")
        allocator = self._owned(allocator_handle, ALLOCATOR, owner)
        if allocator.busy:
            raise ValueError("Allocator already owns a recording command list")
        return allocator

    def _copy(self, command_list, dst, dst_offset, src, src_offset, count):
        destination = self._owned(dst, RESOURCE, command_list.owner)
        source = self._owned(src, RESOURCE, command_list.owner)
        if (struct.unpack_from("<I", source.heap)[0], struct.unpack_from("<I", destination.heap)[0]) != (2, 3):
            raise Unsupported("CopyBufferRegion supports UPLOAD to READBACK resources")
        if count == 0 or src_offset > source.size - count or dst_offset > destination.size - count:
            raise ValueError("CopyBufferRegion exceeds its resource")
        self._record(command_list, (0, dst, dst_offset, src, src_offset, count))

    @staticmethod
    def _record(command_list, *commands):
        if not command_list.busy or command_list.error:
            raise ValueError("Recording requires a valid open command list")
        if len(command_list.commands) + len(commands) > MAX_COMMANDS:
            raise ValueError("Command list exceeds the supported command budget")
        command_list.commands.extend(commands)

    def _descriptor(self, owner, handle, kind=RTV):
        for heap in self.objects.values():
            if (heap.kind == DESCRIPTOR_HEAP and heap.references and heap.owner == owner
                    and struct.unpack_from("<I", heap.desc)[0] == kind):
                offset = handle - heap.descriptor_base
                if 0 <= offset < len(heap.descriptors) * 8 and offset % 8 == 0:
                    return heap.descriptors, offset // 8
        raise ValueError("Invalid or released CPU descriptor handle")

    def _write_shader_descriptor(self, operation, device, args):
        if operation == 323:
            resource, description, handle = args
            texture = self._owned(resource, RESOURCE, device.address)
            if not texture.extent or texture.back_buffer or description:
                raise Unsupported("Only default SRVs on owned RGBA8 textures are available")
            entries, index = self._descriptor(device.address, handle, CBV_SRV_UAV)
            entries[index] = resource
        else:
            description, handle = args
            values = struct.unpack("<4If2I6f", self._read(description, 52))
            if values[:5] != (0, 3, 3, 3, 0.0) or values[5:7] != (1, 1) or any(values[7:]):
                raise Unsupported("Only a point clamp sampler at mip zero is available")
            entries, index = self._descriptor(device.address, handle, SAMPLER)
            entries[index] = values
        self.report("d3d12_shader_descriptor_written", kind="srv" if operation == 323 else "sampler")
        return 0

    def _set_descriptor_heaps(self, command_list, count, address):
        if not command_list.busy or command_list.error or count > 2:
            raise ValueError("Descriptor binding requires an open list and at most two heaps")
        handles = struct.unpack(f"<{count}Q", self._read(address, count * 8)) if count else ()
        types = set()
        for handle in handles:
            heap = self._owned(handle, DESCRIPTOR_HEAP, command_list.owner)
            kind, _, flags, _ = struct.unpack("<4I", heap.desc)
            if not flags or kind in types:
                raise ValueError("Descriptor heaps must be shader-visible with one heap per type")
            types.add(kind)
        if command_list.draw.heaps != handles:
            command_list.draw.tables.clear()
            command_list.draw.heaps = handles
        self.report("d3d12_descriptor_heaps_bound", count=count)
        return 0

    def _texture(self, operation, obj, args):
        if operation == 268:
            desc, iid, out = args
            output = self._output(out)
            layout = bytes(self._read(desc, 16))
            kind, count, flags, node = struct.unpack("<4I", layout)
            if (kind not in (CBV_SRV_UAV, SAMPLER, RTV) or not 1 <= count <= 64 or flags not in (0, 1)
                    or (kind == RTV and flags) or node not in (0, 1)):
                raise Unsupported("Expected an RTV, CBV/SRV/UAV or sampler heap with up to 64 entries")
            return self._child(obj.address, DESCRIPTOR_HEAP, iid, output, desc=layout,
                               descriptors=[0] * count, descriptor_base=0x10000000 + len(self.objects) * 512)
        if operation == 269:
            if args[0] not in (CBV_SRV_UAV, SAMPLER, RTV):
                raise Unsupported("Unsupported descriptor heap type")
            return 8
        if operation == 270:
            struct.pack_into("<Q", self._write(args[0], 8), 0, obj.descriptor_base)
            return args[0]
        if operation == 271:
            resource, desc, handle = args
            texture = self._owned(resource, RESOURCE, obj.address)
            if not texture.extent or desc:
                raise Unsupported("Only default RTVs for owned RGBA8 textures are available")
            entries, index = self._descriptor(obj.address, handle)
            entries[index] = resource
        elif operation == 272:
            handle, color_pointer, count, rects = args
            if count or rects:
                raise Unsupported("Only full render target clears are available")
            entries, index = self._descriptor(obj.owner, handle)
            self._owned(entries[index], RESOURCE, obj.owner)
            color = struct.unpack("<4f", self._read(color_pointer, 16))
            if not all(math.isfinite(value) and 0 <= value <= 1 for value in color):
                raise Unsupported("Clear color must contain finite normalized channels")
            self._record(obj, (2, entries[index], color))
        elif operation == 273:
            count, address = args
            if not 0 < count <= 64:
                raise ValueError("ResourceBarrier requires 1 to 64 entries")
            commands = []
            for kind, flags, resource, subresource, before, after in TRANSITION.iter_unpack(
                    self._read(address, count * TRANSITION.size)):
                texture = self._owned(resource, RESOURCE, obj.owner)
                resource_flags, = struct.unpack_from("<I", texture.desc, 48)
                states = {RENDER_TARGET, COPY_SOURCE} if resource_flags & 1 else {
                    COPY_SOURCE, COPY_DEST, PIXEL_SHADER_RESOURCE}
                if texture.back_buffer:
                    states.add(PRESENT)
                if (kind or flags or not texture.extent or subresource not in (0, 0xffffffff)
                        or before == after or not {before, after} <= states):
                    raise Unsupported("Unsupported RGBA8 texture transition")
                commands.append((1, resource, before, after))
            self._record(obj, *commands)
        elif operation == 274:
            dst, x, y, z, src, box = args
            if x or y or z or box:
                raise Unsupported("Only full-subresource texture transfers are available")
            src_kind, = struct.unpack("<I", self._read(src + 8, 4))
            upload = src_kind == 1
            footprint, image_location = (src, dst) if upload else (dst, src)
            buffer_handle, footprint_kind, offset, fmt, width, height, depth, stride = COPY_LOCATION.unpack(
                self._read(footprint, COPY_LOCATION.size))
            image_handle, image_kind, subresource = struct.unpack("<QI4xI", self._read(image_location, 20))
            texture = self._owned(image_handle, RESOURCE, obj.owner)
            buffer = self._owned(buffer_handle, RESOURCE, obj.owner)
            heap, = struct.unpack_from("<I", buffer.heap)
            if ((image_kind, subresource, footprint_kind, fmt, depth) != (0, 0, 1, RGBA8, 1)
                    or texture.extent != (width, height) or heap != (2 if upload else 3)):
                raise Unsupported("CopyTextureRegion requires an RGBA8 texture and matching buffer footprint")
            if offset % 512 or stride % 256 or stride < width * 4 or offset + stride * (height - 1) + width * 4 > buffer.size:
                raise ValueError("Texture footprint is misaligned or out of bounds")
            if upload:
                self._record(obj, (5, image_handle, buffer_handle, offset, stride))
            else:
                self._record(obj, (3, buffer_handle, offset, image_handle, stride))
        return 0

    def _execute(self, queue, count, address):
        if not 0 < count <= 64:
            raise ValueError("ExecuteCommandLists requires 1 to 64 lists")
        handles = struct.unpack(f"<{count}Q", self._read(address, count * 8))
        batch, states, initialized = [], {}, set()
        copies = clears = texture_copies = texture_uploads = draws = recorded = 0
        for handle in handles:
            command_list = self._owned(handle, COMMAND_LIST, queue.owner)
            if command_list.busy or command_list.error:
                raise ValueError("ExecuteCommandLists requires valid closed command lists")
            allocator = self._owned(command_list.allocator, ALLOCATOR, queue.owner)
            if allocator.generation != command_list.generation:
                raise ValueError("The command list's allocator was reset after recording")
            recorded += len(command_list.commands)
            if recorded > MAX_COMMANDS:
                raise ValueError("Submission exceeds the supported command budget")
            for kind, *parameters in command_list.commands:
                if kind == 0:
                    dst, dst_offset, src, src_offset, size = parameters
                    destination = self._owned(dst, RESOURCE, queue.owner)
                    source = self._owned(src, RESOURCE, queue.owner)
                    batch.append(VulkanCommand(0, destination.native, dst_offset, source.native, src_offset, size))
                    copies += 1
                elif kind == 1:
                    handle, before, after = parameters
                    texture = self._owned(handle, RESOURCE, queue.owner)
                    if states.get(handle, texture.state) != before:
                        raise ValueError("Transition state does not match the texture")
                    states[handle] = after
                elif kind == 2:
                    handle, color = parameters
                    texture = self._owned(handle, RESOURCE, queue.owner)
                    if states.get(handle, texture.state) != RENDER_TARGET:
                        raise ValueError("Clear requires RENDER_TARGET state")
                    if not texture.initialized and handle not in initialized:
                        batch.append(VulkanCommand(1, texture.native))
                        initialized.add(handle)
                    batch.append(VulkanCommand(2, texture.native, color=(C.c_float * 4)(*color)))
                    clears += 1
                elif kind == 3:
                    dst, dst_offset, src, stride = parameters
                    texture = self._owned(src, RESOURCE, queue.owner)
                    destination = self._owned(dst, RESOURCE, queue.owner)
                    if (states.get(src, texture.state) != COPY_SOURCE
                            or not (texture.initialized or src in initialized)):
                        raise ValueError("Texture readback requires an initialized image in COPY_SOURCE state")
                    batch.append(VulkanCommand(3, destination.native, dst_offset, texture.native, 0, stride))
                    texture_copies += 1
                elif kind == 4:
                    target, pso, first, vertices, viewport, scissor, constants, tables = parameters
                    texture = self._owned(target, RESOURCE, queue.owner)
                    pipeline = self._owned(pso, PIPELINE, queue.owner)
                    if (states.get(target, texture.state) != RENDER_TARGET
                            or not (texture.initialized or target in initialized)):
                        raise ValueError("Draw requires an initialized RENDER_TARGET attachment")
                    sampled = None
                    if tables:
                        srv, sampler = (self._owned(handle, DESCRIPTOR_HEAP, queue.owner).descriptors[index]
                                        for handle, index in tables)
                        source = self._owned(srv, RESOURCE, queue.owner)
                        if (not sampler or srv == target or states.get(srv, source.state) != PIXEL_SHADER_RESOURCE
                                or not (source.initialized or srv in initialized)):
                            raise ValueError("Sampling requires a separate, initialized PIXEL_SHADER_RESOURCE")
                        sampled = source.native
                    batch.append(VulkanCommand(4, texture.native, 0, pipeline.native, first, vertices,
                                               viewport=(C.c_float * 6)(*viewport),
                                               scissor=(C.c_int32 * 4)(*scissor),
                                               constants=(C.c_uint32 * 32)(*constants), sampled_image=sampled))
                    draws += 1
                elif kind == 5:
                    target, source, offset, stride = parameters
                    texture = self._owned(target, RESOURCE, queue.owner)
                    buffer = self._owned(source, RESOURCE, queue.owner)
                    if states.get(target, texture.state) != COPY_DEST or buffer.maps:
                        raise ValueError("Texture upload requires COPY_DEST and an unmapped source")
                    if not texture.initialized and target not in initialized:
                        batch.append(VulkanCommand(1, texture.native))
                        initialized.add(target)
                    batch.append(VulkanCommand(5, texture.native, 0, buffer.native, offset, stride))
                    texture_uploads += 1
        device = self._get(queue.owner, DEVICE)
        if device.error:
            raise ValueError("The D3D12 device was removed")
        commands = (VulkanCommand * len(batch))(*batch)
        result = self.backend.submit_commands(device.native, commands, len(batch))
        if result:
            raise VulkanFailure(result)
        for handle, state in states.items():
            self.objects[handle].state = state
        for handle in initialized:
            self.objects[handle].initialized = True
        self.report("d3d12_submission_completed", command_lists=count, copies=copies, clears=clears,
                    texture_copies=texture_copies, texture_uploads=texture_uploads, draws=draws, backend="vulkan")

    def _command(self, operation, obj, args):
        if operation == 253:
            kind, iid, out = args
            output = self._output(out)
            if kind != 0:
                raise Unsupported("Only DIRECT command allocators are available")
            return self._child(obj.address, ALLOCATOR, iid, output)
        if operation == 254:
            node, kind, handle, pso, iid, out = args
            output = self._output(out)
            if node not in (0, 1) or kind != 0:
                raise Unsupported("Only single-node DIRECT command lists are available")
            allocator = self._start_list(obj.address, handle, pso)
            result = self._child(obj.address, COMMAND_LIST, iid, output, allocator=handle,
                                 generation=allocator.generation, busy=True, draw=DrawBindings())
            if result == 0:
                allocator.busy = True
            return result
        if operation == 255:
            if not obj.busy:
                raise ValueError("Command list is already closed")
            self._get(obj.allocator, ALLOCATOR).busy = False
            obj.busy = False
            return obj.error
        if operation == 256:
            if obj.busy or obj.error:
                raise ValueError("Reset requires a successfully closed command list")
            handle, pso = args
            allocator = self._start_list(obj.owner, handle, pso)
            obj.allocator, obj.generation = handle, allocator.generation
            obj.busy = allocator.busy = True
            obj.commands.clear()
            obj.draw = DrawBindings()
        elif operation == 257:
            self._copy(obj, *args)
        elif operation == 258:
            self._execute(obj, *args)
        elif operation == 259:
            if obj.busy:
                raise ValueError("Cannot reset an allocator with an open command list")
            obj.generation += 1
        elif operation == 260:
            initial, flags, iid, out = args
            output = self._output(out)
            if flags:
                raise Unsupported("Shared and non-default fences are unavailable")
            return self._child(obj.address, FENCE, iid, output, completed=initial)
        elif operation in (261, 265):
            fence = self._owned(args[0], FENCE, obj.owner)
            device = self._get(obj.owner, DEVICE)
            if device.error:
                return DEVICE_REMOVED
            self._poll_fence(fence)
            if operation == 261:
                if len(fence.signals) >= MAX_PENDING_SIGNALS:
                    return E_OUTOFMEMORY
                signal = self.backend.checked(self.backend.signal_create, device.native)
                fence.signals.append((signal, args[1]))
                self.event_changed.notify_all()
                self.report("d3d12_fence_queued", value=args[1])
            elif fence.completed < args[1]:
                raise Unsupported("A queue wait for an incomplete fence requires asynchronous scheduling")
        elif operation == 262:
            if self._get(obj.owner, DEVICE).error:
                return (1 << 64) - 1
            self._poll_fence(obj)
            return obj.completed
        elif operation == 263:
            self._poll_fence(obj)
            self._publish_fence(obj, args[0])
        elif operation == 264:
            value, event = args
            if event:
                return self._arm_event(obj, value, event)
            if self._get(obj.owner, DEVICE).error:
                return DEVICE_REMOVED
            self._poll_fence(obj, target=value)
            if obj.completed < value:
                raise Unsupported("No queued Vulkan fence signal can satisfy the wait")
        elif operation == 266:
            return obj.error
        return 0

    def _poll_fence(self, fence, *, target=None, timeout_ns=None):
        if target is not None and fence.completed >= target:
            return
        # Only block if this session has already queued a signal that can satisfy the wait.
        wait = target is not None and any(value >= target for _, value in fence.signals)
        deadline = monotonic_ns() + timeout_ns if timeout_ns is not None else None
        while fence.signals:
            signal, value = fence.signals[0]
            timeout = 0
            if wait:
                timeout = (1 << 64) - 1 if deadline is None else max(0, deadline - monotonic_ns())
            result = self.backend.signal_wait(signal, timeout)
            if result in (1, 2):  # VK_NOT_READY / VK_TIMEOUT
                return
            if result:
                self._get(fence.owner, DEVICE).error = DEVICE_REMOVED
                raise VulkanFailure(result)
            self.backend.signal_destroy(signal)
            fence.signals.popleft()
            self._publish_fence(fence, value)
            if target is not None and value >= target:
                return

    def _publish_fence(self, fence, value):
        fence.completed = value
        for event in self.events.values():
            if event.fence == fence.address and value >= event.threshold:
                event.signaled = True
                event.fence = 0
                self._release(fence.address)
                self.event_changed.notify_all()

    def _arm_event(self, fence, target, token):
        event = self.events.get(token)
        if event is None:
            raise ValueError("Invalid fence event handle")
        if self._get(fence.owner, DEVICE).error:
            return DEVICE_REMOVED
        self._poll_fence(fence, target=target, timeout_ns=0)
        if event.fence:
            raise Unsupported("The event already has a pending fence registration")
        if fence.completed >= target:
            event.signaled = True
        else:
            event.fence, event.threshold = fence.address, target
            fence.references += 1
        self.event_changed.notify_all()
        return 0

    def is_event_handle(self, token):
        return EVENT_BASE <= token < self.next_event

    def _forget_event(self, token):
        event = self.events.pop(token)
        if event.fence:
            self._release(event.fence)
        self.event_changed.notify_all()

    def _wait_event(self, token, event, milliseconds):
        deadline = None if milliseconds == INFINITE else monotonic_ns() + milliseconds * 1_000_000
        while not event.signaled:
            timeout = None if deadline is None else max(0, deadline - monotonic_ns())
            if self.events.get(token) is not event:
                raise KeyError(token)
            if event.fence:
                fence = self._get(event.fence, FENCE)
                if self._get(fence.owner, DEVICE).error:
                    raise VulkanFailure(-4)
                self._poll_fence(fence, target=event.threshold, timeout_ns=timeout)
                if event.signaled:
                    break
            if deadline is not None and monotonic_ns() >= deadline:
                return WAIT_TIMEOUT
            self.event_changed.wait(None if deadline is None else max(0, deadline - monotonic_ns()) / 1e9)
        if not event.manual:
            event.signaled = False
        return 0

    def event_call(self, operation, args, error_out):
        with self.lock:
            try:
                if operation == 325:
                    security, manual, initial, name = args
                    if security or name:
                        raise Unsupported("Only unnamed fence events with default attributes are available")
                    if len(self.events) >= 64 or self.next_event >= EVENT_BASE + (1 << 20):
                        error_out[0] = 8   # ERROR_NOT_ENOUGH_MEMORY
                        return 0
                    token = self.next_event
                    self.next_event += 1
                    self.events[token] = FenceEvent(bool(manual), bool(initial))
                    return token
                token = args[0]
                event = self.events[token]
                if operation == 326:
                    return self._wait_event(token, event, args[1])
                if operation == 327:
                    event.signaled = False
                else:
                    self._forget_event(token)
                return 1
            except (KeyError, Unsupported, VulkanFailure) as error:
                error_out[0] = 6 if isinstance(error, KeyError) else 50 if isinstance(error, Unsupported) else 31
                self.report("d3d12_event_error", operation=operation,
                            reason="Invalid event handle" if isinstance(error, KeyError) else str(error))
                return INFINITE if operation == 326 else 0

    def _create_graphics(self, operation, device, args):
        iid, out = args[-2:]
        output = self._output(out)
        if operation == 311:
            node, address, length = args[:3]
            if node not in (0, 1) or not 36 <= length <= 4096:
                raise ValueError("Invalid root signature node or size")
            dwords, tables = root_layout(self._read_root_blob(address, length))
            return self._child(device.address, ROOT, iid, output, dwords=dwords, root_tables=tables)
        if not self._iid(iid, PIPELINE):
            return E_NOINTERFACE
        root, vs, vs_size, ps, ps_size = pipeline_inputs(self._read(args[0], 656))
        signature = self._owned(root, ROOT, device.address)
        if device.error:
            return DEVICE_REMOVED
        if not all(36 <= size <= 8192 for size in (vs_size, ps_size)):
            raise ValueError("Shader bytecode exceeds the supported container size")
        self._limit()
        vertex, vertex_id, vs_format = compile_stage(bytes(self._read(vs, vs_size)), "vert", signature.dwords,
                                                      dxil_spirv=self.dxil_spirv)
        pixel, _, ps_format = compile_stage(bytes(self._read(ps, ps_size)), "frag", signature.dwords,
                                            dxil_spirv=self.dxil_spirv, sampled=bool(signature.root_tables))
        create = self.backend.sampled_pipeline_create if signature.root_tables else self.backend.pipeline_create
        native = self.backend.checked(create, device.native, vertex, len(vertex),
                                      pixel, len(pixel), signature.dwords)
        shader = vs_format if vs_format == ps_format else f"{vs_format}/{ps_format}"
        self.report("d3d12_pipeline_created", root_dwords=signature.dwords, backend="vulkan", shader=shader,
                    sampled=bool(signature.root_tables))
        return self._insert(output, PIPELINE, device.address, native=native, dwords=signature.dwords,
                            uses_vertex_id=vertex_id, zero_first_vertex=vs_format == "dxil",
                            root_tables=signature.root_tables)

    def _draw_command(self, operation, command_list, args):
        state = command_list.draw
        if not command_list.busy or command_list.error:
            raise ValueError("Graphics state requires a valid open command list")
        if operation == 313:
            root = self._owned(args[0], ROOT, command_list.owner)
            if state.root != args[0]:
                state.root = args[0]
                state.constants = [None] * root.dwords
                state.tables.clear()
        elif operation == 314:
            self._owned(args[0], PIPELINE, command_list.owner)
            state.pipeline = args[0]
        elif operation == 315:
            index, count, address, offset = args
            root = self._owned(state.root, ROOT, command_list.owner)
            if index or not 0 < count <= root.dwords - offset:
                raise ValueError("Graphics root constant write exceeds parameter zero")
            state.constants[offset:offset + count] = struct.unpack(f"<{count}I", self._read(address, count * 4))
        elif operation == 316:
            count, handles, _, depth = args
            if count != 1 or depth:
                raise Unsupported("Only one RTV and no depth descriptor are available")
            handle, = struct.unpack("<Q", self._read(handles, 8))
            entries, index = self._descriptor(command_list.owner, handle)
            self._owned(entries[index], RESOURCE, command_list.owner)
            state.target = entries[index]
        elif operation == 317:
            if args[0] != 4:
                raise Unsupported("Only triangle-list topology is available")
            state.topology = args[0]
        elif operation in (318, 319):
            count, address = args
            if count != 1:
                raise Unsupported("Only one viewport and scissor are available")
            if operation == 318:
                viewport = struct.unpack("<6f", self._read(address, 24))
                if not all(math.isfinite(value) for value in viewport) or not 0 <= viewport[4] <= viewport[5] <= 1:
                    raise ValueError("Invalid viewport")
                state.viewport = viewport
            else:
                state.scissor = struct.unpack("<4i", self._read(address, 16))
        elif operation == 320:
            self._record_draw(command_list, *args)
        elif operation == 329:
            index, handle = args
            root = self._owned(state.root, ROOT, command_list.owner)
            if not 1 <= index <= len(root.root_tables):
                raise ValueError("Root parameter is not a descriptor table")
            kind = root.root_tables[index - 1]
            for address in state.heaps:
                heap = self._owned(address, DESCRIPTOR_HEAP, command_list.owner)
                offset = handle - GPU_DESCRIPTOR_BASE - heap.descriptor_base
                if (struct.unpack_from("<I", heap.desc)[0] != kind
                        or not 0 <= offset < 8 * len(heap.descriptors) or offset % 8):
                    continue
                entry = heap.descriptors[offset // 8]
                if not entry:
                    raise ValueError("Root table selects an unwritten descriptor")
                if kind == CBV_SRV_UAV:
                    self._owned(entry, RESOURCE, command_list.owner)
                state.tables[index] = address, offset // 8
                self.report("d3d12_root_table_bound", index=index)
                return 0
            raise ValueError("Root table handle is outside the bound shader-visible heap")
        return 0

    def _record_draw(self, command_list, vertices, instances, first, instance):
        state = command_list.draw
        pipeline = self._owned(state.pipeline, PIPELINE, command_list.owner)
        root = self._owned(state.root, ROOT, command_list.owner)
        target = self._owned(state.target, RESOURCE, command_list.owner)
        if root.dwords != pipeline.dwords or root.root_tables != pipeline.root_tables or None in state.constants:
            raise ValueError("Graphics root constants are unbound or incompatible with the PSO")
        if len(state.tables) != len(root.root_tables):
            raise ValueError("Graphics root descriptor tables are unbound")
        if (instances != 1 or instance or not 0 < vertices <= 1024 or first >= 1 << 31
                or (pipeline.zero_first_vertex and first)
                or (pipeline.uses_vertex_id and first + vertices > root.dwords // 4)):
            raise Unsupported("Draw exceeds the supported vertex or instance range")
        if not target.extent or not (state.topology and state.viewport and state.scissor):
            raise ValueError("Draw requires topology, viewport, scissor and a render target")
        width, height = target.extent
        x, y, w, h, _, _ = state.viewport
        left, top, right, bottom = state.scissor
        if (x < 0 or y < 0 or not 0 < w <= width - x or not 0 < h <= height - y
                or not 0 <= left < right <= width or not 0 <= top < bottom <= height):
            raise ValueError("Viewport or scissor exceeds the render target")
        self._record(command_list, (4, state.target, state.pipeline, first, vertices, state.viewport, state.scissor,
                                    tuple(state.constants), tuple(state.tables[index] for index in sorted(state.tables))))

    def _unsupported(self, obj, slot):
        names = {(DEVICE, 10): "CreateGraphicsPipelineState", (DEVICE, 11): "CreateComputePipelineState",
                 (DEVICE, 13): "CheckFeatureSupport", (DEVICE, 16): "CreateRootSignature",
                 (DEVICE, 18): "CreateShaderResourceView", (DEVICE, 38): "GetCopyableFootprints",
                 (RESOURCE, 11): "GetGPUVirtualAddress", (COMMAND_LIST, 12): "DrawInstanced",
                 (COMMAND_LIST, 13): "DrawIndexedInstanced", (COMMAND_LIST, 14): "Dispatch",
                 (COMMAND_LIST, 25): "SetPipelineState", (COMMAND_LIST, 28): "SetDescriptorHeaps"}
        self.report("d3d12_unavailable", interface=KINDS[obj.kind], method=names.get((obj.kind, slot), f"slot {slot}"))
        scalar_or_void = ({15, *range(17, 27), 38, 42, 43}, set(range(8, 14)), {11}, set(),
                          set(range(11, 60)), set(), {10}, {13, 14, 20, 23}, {23, 33}, set(), set(), set())
        if slot in scalar_or_void[obj.kind]:
            if obj.kind == COMMAND_LIST:
                obj.error = E_NOTIMPL
            else:
                self.failed = True
            return 0
        return E_NOTIMPL

    def invoke(self, operation, args):
        with self.lock:
            return self._invoke(operation, args)

    def _invoke(self, operation, args):
        try:
            if operation in range(300, 311):
                return self._dxgi(operation, args)
            if operation == 240:
                return self._device(*args)
            if operation == 330:
                return self._serialize_root(*args)
            if operation == 331:
                return self._scarlett_device(*args)
            if operation == 332:
                self._write(args[0], 32)
                raise Unsupported("Scarlett GPU address windows, page tables and preservation are unavailable")
            if operation == 245:
                return self._queue(*args)
            if operation == 246:
                return self._resource(*args)
            obj = self._get(args[0])
            if operation in (333, 334):
                if obj.kind != BLOB:
                    raise ValueError("Expected an ID3DBlob")
                return C.addressof(obj.payload) if operation == 333 else len(obj.payload)
            if 311 <= operation <= 320 or operation == 329:
                if operation <= 312 and obj.kind == DEVICE:
                    return self._create_graphics(operation, obj, args[1:])
                if operation >= 313 and obj.kind == COMMAND_LIST:
                    return self._draw_command(operation, obj, args[1:])
                raise ValueError("Wrong interface for graphics operation")
            if operation in range(253, 268):
                expected = (DEVICE, DEVICE, COMMAND_LIST, COMMAND_LIST, COMMAND_LIST, QUEUE, ALLOCATOR,
                            DEVICE, QUEUE, FENCE, FENCE, FENCE, QUEUE, DEVICE, COMMAND_LIST)
                if obj.kind != expected[operation - 253]:
                    raise ValueError("Wrong interface for the command")
                return self._command(operation, obj, args[1:])
            if operation == 321:
                if obj.kind != DESCRIPTOR_HEAP:
                    raise ValueError("Expected a D3D12 descriptor heap")
                output = self._write(args[1], 8)
                flags, = struct.unpack_from("<I", obj.desc, 8)
                struct.pack_into("<Q", output, 0, GPU_DESCRIPTOR_BASE + obj.descriptor_base if flags else 0)
                return args[1]
            if operation == 322:
                if obj.kind != COMMAND_LIST:
                    raise ValueError("Expected a D3D12 graphics command list")
                return self._set_descriptor_heaps(obj, *args[1:])
            if operation in (323, 324):
                if obj.kind != DEVICE:
                    raise ValueError("Expected a D3D12 device")
                return self._write_shader_descriptor(operation, obj, args[1:])
            if operation in range(268, 275):
                expected = (DEVICE, DEVICE, DESCRIPTOR_HEAP, DEVICE, COMMAND_LIST, COMMAND_LIST, COMMAND_LIST)
                if obj.kind != expected[operation - 268]:
                    raise ValueError("Wrong interface for the texture operation")
                return self._texture(operation, obj, args[1:])
            if operation in (241, 250):
                pointer = obj.owner if operation == 250 else args[0]
                output = self._output(args[2])
                target = self._get(pointer)
                if not self._iid(args[1], target.kind):
                    return E_NOINTERFACE
                self._retain(target)
                struct.pack_into("<Q", output, 0, pointer)
                return 0
            if operation == 242:
                return self._retain(obj)
            if operation == 243:
                return self._release(args[0])
            if operation == 244:
                if obj.kind != DEVICE:
                    raise ValueError("Expected a D3D12 device")
                return 1
            if operation == 249:
                self._write(args[1], len(obj.desc))[:] = obj.desc
                return args[1]
            if operation == 252:
                return self._unsupported(obj, args[1])
            if obj.kind != RESOURCE:
                raise ValueError("Expected a D3D12 resource")
            if operation == 251:
                properties = self._write(args[1], HEAP_DESC.size) if args[1] else None
                flags = self._write(args[2], 4) if args[2] else None
                if properties is not None:
                    properties[:] = obj.heap
                if flags is not None:
                    struct.pack_into("<I", flags, 0, 0)
                return 0
            if operation == 247:
                output = self._output(args[3])
                self._range(obj, args[1], args[2])
                mapped = self.backend.checked(self.backend.buffer_map, obj.native)
                obj.map_address = mapped
                obj.maps += 1
                struct.pack_into("<Q", output, 0, mapped)
            elif operation == 248:
                self._range(obj, args[1], args[2])
                if not obj.maps:
                    raise ValueError("Unmap requires a live map")
                obj.maps -= 1
                if not obj.maps:
                    self.backend.buffer_unmap(obj.native)
                    obj.map_address = 0
                    obj.map_generation += 1
            return 0
        except (AttributeError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            self.report("d3d12_error", api=D3D12_OPERATIONS[operation], reason=str(error))
            if operation in (309, 310):
                return 0
            if operation == 304:
                self.failed = True
                return 0xffffffff
            if operation in (257, 258, 272, 273, 274, 322, 329) or 313 <= operation <= 320:
                target = self.objects.get(args[0])
                if target is not None and target.kind == (QUEUE if operation == 258 else COMMAND_LIST):
                    if operation != 258:
                        target.error = E_NOTIMPL if isinstance(error, (Unsupported, ShaderUnsupported)) else E_INVALIDARG
                    else:
                        self._get(target.owner, DEVICE).error = DEVICE_REMOVED
                else:
                    self.failed = True
                return 0
            if operation == 262:
                return (1 << 64) - 1
            if operation in (242, 243, 244, 248, 249, 269, 270, 271, 321, 323, 324, 333, 334):
                self.failed = True
                return 0
            if isinstance(error, VulkanFailure):
                return error.status
            if isinstance(error, (Unsupported, ShaderUnsupported)):
                return E_NOTIMPL
            return E_INVALIDARG if isinstance(error, ValueError) else E_FAIL
