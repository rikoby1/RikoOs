"""Translate documented Win64 Vulkan startup calls to the native host loader."""
import ctypes as C
import struct
import sys


VULKAN_DLL = "vulkan-1.dll"
VULKAN_OPERATIONS = dict(enumerate((
    "vkGetInstanceProcAddr", "vkEnumerateInstanceVersion", "vkEnumerateInstanceExtensionProperties",
    "vkEnumerateInstanceLayerProperties", "vkCreateInstance", "vkDestroyInstance", "vkEnumeratePhysicalDevices",
    "vkGetPhysicalDeviceQueueFamilyProperties",
), 232))
GLOBAL_NAMES = frozenset(VULKAN_OPERATIONS[index] for index in range(232, 237))
INSTANCE_NAMES = {"vkGetInstanceProcAddr", "vkDestroyInstance", "vkEnumeratePhysicalDevices",
                  "vkGetPhysicalDeviceQueueFamilyProperties"}
VK_ERROR_INITIALIZATION_FAILED = -3
VK_ERROR_EXTENSION_NOT_PRESENT = -7
VK_ERROR_FEATURE_NOT_PRESENT = -8
MAX_ITEMS = 4096


class _ApplicationInfo(C.Structure):
    _fields_ = [("kind", C.c_uint32), ("next", C.c_void_p), ("app", C.c_char_p), ("app_version", C.c_uint32),
                ("engine", C.c_char_p), ("engine_version", C.c_uint32), ("api_version", C.c_uint32)]


class _InstanceInfo(C.Structure):
    _fields_ = [("kind", C.c_uint32), ("next", C.c_void_p), ("flags", C.c_uint32),
                ("app", C.POINTER(_ApplicationInfo)), ("layer_count", C.c_uint32),
                ("layers", C.POINTER(C.c_char_p)), ("ext_count", C.c_uint32), ("extensions", C.POINTER(C.c_char_p))]


class Unavailable(ValueError):
    pass


class VulkanSession:
    def __init__(self, exports, readable, writable, report):
        self.exports = exports
        self.readable, self.writable = readable, writable
        self.report = report
        self.loader = None
        self.instances = {}
        self.physical_ids = {}
        self.next_handle = 1

    def _host(self, name, arguments, result=C.c_int32):
        if self.loader is None:
            self.loader = C.WinDLL("vulkan-1.dll") if sys.platform == "win32" else C.CDLL("libvulkan.so.1")
        func = getattr(self.loader, name)
        func.argtypes = arguments
        func.restype = result
        return func

    def _handle(self):
        value = self.next_handle
        self.next_handle += 1
        return value

    @staticmethod
    def _span(regions, address, count):
        for base, region in regions:
            offset = address - base
            if address and 0 <= offset < len(region) and 0 <= count <= len(region) - offset:
                return memoryview(region).cast("B")[offset:offset + count]
        raise ValueError("Vulkan pointer is outside owned guest memory")

    def _string(self, address):
        for base, region in self.readable:
            offset = address - base
            if address and 0 <= offset < len(region):
                data = bytes(memoryview(region).cast("B")[offset:offset + 256])
                result, terminator, _ = data.partition(b"\0")
                if terminator:
                    return result
        raise ValueError("Vulkan string is outside owned memory or unterminated")

    def _names(self, pointer, count):
        if count > 64:
            raise ValueError("Vulkan name array exceeds application limit")
        if not count:
            return None
        names = struct.unpack(f"<{count}Q", self._span(self.readable, pointer, count * 8))
        return (C.c_char_p * count)(*(self._string(name) for name in names))

    def _create(self, info, allocator, output):
        guest = self._span(self.writable, output, 8)
        if allocator:
            raise Unavailable("Custom Vulkan allocator callbacks are unavailable")
        if len(self.instances) >= 16:
            raise Unavailable("Vulkan instance limit reached")
        kind, chain, flags, app, layers, layer_names, extensions, _ext_names = struct.unpack(
            "<I4xQI4xQI4xQI4xQ", self._span(self.readable, info, 64),
        )
        if kind != 1 or chain or flags:
            raise Unavailable("Unsupported Vulkan instance create flags or extension chain")
        if extensions:
            self.report("vulkan_unavailable", api="vkCreateInstance", reason="No instance extensions in this profile")
            return VK_ERROR_EXTENSION_NOT_PRESENT
        app_info = None
        if app:
            app_kind, app_chain, name, app_version, engine, engine_version, api = struct.unpack(
                "<I4xQQI4xQII", self._span(self.readable, app, 48),
            )
            if app_kind != 0 or app_chain:
                raise Unavailable("Unsupported Vulkan application info extension chain")
            app_info = _ApplicationInfo(0, None, self._string(name) if name else None, app_version,
                                        self._string(engine) if engine else None, engine_version, api)
        layer_values = self._names(layer_names, layers)
        request = _InstanceInfo(1, None, 0, C.pointer(app_info) if app_info is not None else None,
                                layers, layer_values, 0, None)
        func = self._host("vkCreateInstance", [C.POINTER(_InstanceInfo), C.c_void_p, C.POINTER(C.c_void_p)])
        native = C.c_void_p()
        result = func(C.byref(request), None, C.byref(native))
        if result == 0:
            if not native.value:
                raise RuntimeError("Host Vulkan returned an empty instance")
            handle = self._handle()
            self.instances[handle] = native.value
            struct.pack_into("<Q", guest, 0, handle)
            self.report("vulkan_instance_created")
        return result

    def _destroy(self, instance, allocator):
        if allocator:
            raise Unavailable("Custom Vulkan allocator callbacks are unavailable")
        if instance:
            if instance not in self.instances:
                raise ValueError("Invalid Vulkan instance handle")
            self._host("vkDestroyInstance", [C.c_void_p, C.c_void_p], result=None)(self.instances[instance], None)
            del self.instances[instance]
            self.physical_ids = {key: value for key, value in self.physical_ids.items() if key[0] != instance}
        return 0

    def close(self):
        for instance in tuple(self.instances):
            self._destroy(instance, 0)

    def _enumerate(self, api, prefix_types, prefix_args, ptr_count, ptr_output, stride, *, instance=None,
                   hide_extensions=False, void_api=False):
        count_bytes = self._span(self.writable, ptr_count, 4)
        capacity = struct.unpack("<I", count_bytes)[0] if ptr_output else 0
        if capacity > MAX_ITEMS:
            raise ValueError("Vulkan enumeration capacity exceeds application limit")
        byte_count = capacity * stride
        if ptr_output and byte_count and ptr_count < ptr_output + byte_count and ptr_output < ptr_count + 4:
            raise ValueError("Vulkan enumeration outputs overlap")
        output = self._span(self.writable, ptr_output, byte_count) if ptr_output else None
        count = C.c_uint32(capacity)
        data = C.create_string_buffer(max(1, byte_count)) if ptr_output else None
        func = self._host(api, [*prefix_types, C.POINTER(C.c_uint32), C.c_void_p],
                          None if void_api else C.c_int32)
        result = func(*prefix_args, C.byref(count), None if hide_extensions else data)
        if void_api:
            result = 0
        if result in (0, 5):
            if hide_extensions:
                # Host WSI or debug extensions lack Win64 dispatch thunks.
                count.value = 0
            if ptr_output and count.value > capacity:
                raise RuntimeError("Host Vulkan exceeded the requested capacity")
            if output is not None:
                size = count.value * stride
                if instance is None:
                    output[:size] = data.raw[:size]
                else:
                    for index, native in enumerate(struct.unpack_from(f"<{count.value}Q", data.raw)):
                        key = instance, native
                        if key not in self.physical_ids:
                            self.physical_ids[key] = self._handle()
                        struct.pack_into("<Q", output, index * stride, self.physical_ids[key])
            struct.pack_into("<I", count_bytes, 0, count.value)
        return result

    def invoke(self, operation, args):
        api = VULKAN_OPERATIONS[operation]
        try:
            if operation == 232:
                instance, address = args
                name = self._string(address).decode("ascii")
                if instance and instance not in self.instances:
                    raise ValueError("Invalid Vulkan instance handle")
                allowed = name in GLOBAL_NAMES if not instance else name in INSTANCE_NAMES
                if not allowed:
                    self.report("vulkan_unavailable", api=name)
                    return 0
                return self.exports[VULKAN_DLL, name]
            if operation == 233:
                output = self._span(self.writable, args[0], 4)
                version = C.c_uint32()
                result = self._host(api, [C.POINTER(C.c_uint32)])(C.byref(version))
                if result == 0:
                    struct.pack_into("<I", output, 0, version.value)
                return result
            if operation == 234:
                layer, count, output = args
                return self._enumerate(api, [C.c_char_p], [self._string(layer) if layer else None],
                                       count, output, 260, hide_extensions=True)
            if operation == 235:
                return self._enumerate(api, (), (), *args, 520)
            if operation == 236:
                return self._create(*args)
            if operation == 237:
                return self._destroy(*args)
            if operation == 239:
                physical, count, output = args
                native = next((key[1] for key, handle in self.physical_ids.items() if handle == physical), None)
                if native is None:
                    raise ValueError("Invalid Vulkan physical-device handle")
                return self._enumerate(api, [C.c_void_p], [native], count, output, 24, void_api=True)
            instance, count, output = args
            if instance not in self.instances:
                raise ValueError("Invalid Vulkan instance handle")
            return self._enumerate(api, [C.c_void_p], [self.instances[instance]], count, output, 8, instance=instance)
        except (AttributeError, OSError, RuntimeError, ValueError) as error:
            self.report("vulkan_error", api=api, reason=str(error))
            if operation in (232, 237, 239):
                return 0
            return VK_ERROR_FEATURE_NOT_PRESENT if isinstance(error, Unavailable) else VK_ERROR_INITIALIZATION_FAILED
