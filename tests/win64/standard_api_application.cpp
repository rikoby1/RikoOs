// A freestanding Win64 program using only documented Win32 and Vulkan imports.
struct InstanceInfo {
    unsigned kind;
    const void* next;
    unsigned flags;
    const void* app;
    unsigned layers;
    const char* const* layer_names;
    unsigned extensions;
    const char* const* extension_names;
};
static_assert(sizeof(InstanceInfo) == 64);
struct QueueFamily {
    unsigned flags, count, timestamp_bits, granularity[3];
};
static_assert(sizeof(QueueFamily) == 24);

extern "C" {
__declspec(dllimport) void* CreateFileW(const wchar_t*, unsigned, unsigned, void*, unsigned, unsigned, void*);
__declspec(dllimport) int ReadFile(void*, void*, unsigned, unsigned*, void*);
__declspec(dllimport) int GetFileSizeEx(void*, long long*);
__declspec(dllimport) int SetFilePointerEx(void*, long long, long long*, unsigned);
__declspec(dllimport) int CloseHandle(void*);
__declspec(dllimport) unsigned GetLastError();
__declspec(dllimport) void* vkGetInstanceProcAddr(void*, const char*);
__declspec(dllimport) int vkEnumerateInstanceExtensionProperties(const char*, unsigned*, void*);
__declspec(dllimport) int vkEnumerateInstanceLayerProperties(unsigned*, void*);
__declspec(dllimport) int vkCreateInstance(const InstanceInfo*, const void*, void**);
__declspec(dllimport) void vkDestroyInstance(void*, const void*);
__declspec(dllimport) int vkEnumeratePhysicalDevices(void*, unsigned*, void**);
}

static const wchar_t path[] = L"D:\\data.bin";
static const wchar_t* volatile source_path = path;
static char buffer[8] = {'x'};
static unsigned count = 77;
static long long size = -1, position = -1;
static void* instance = reinterpret_cast<void*>(1);
static void* adapter = reinterpret_cast<void*>(1);
static const InstanceInfo info = {1, nullptr, 0, nullptr, 0, nullptr, 0, nullptr};
static QueueFamily queues[16] = {{1, 1, 0, {0, 0, 0}}};

extern "C" unsigned riko_entry() {
    const auto invalid = reinterpret_cast<void*>(~0ull);
    if (CreateFileW(source_path, 0x40000000, 1, nullptr, 3, 0x80, nullptr) != invalid || GetLastError() != 5)
        return 10;
    auto file = CreateFileW(source_path, 0x80000000, 1, nullptr, 3, 0x80, nullptr);
    if (file == invalid || !GetFileSizeEx(file, &size) || size != 10) return 11;
    if (!SetFilePointerEx(file, -4, &position, 2) || position != 6) return 12;
    if (ReadFile(file, const_cast<wchar_t*>(path), 1, &count, nullptr) || GetLastError() != 87) return 13;
    if (!ReadFile(file, buffer, sizeof(buffer), &count, nullptr) || count != 4 ||
        buffer[0] != 'R' || buffer[1] != 'K' || buffer[2] != 'O' || buffer[3] != '!') return 14;
    if (!ReadFile(file, buffer, sizeof(buffer), &count, nullptr) || count || !CloseHandle(file)) return 15;
    if (ReadFile(file, buffer, 1, &count, nullptr) || GetLastError() != 6) return 16;

    using GetVersion = int (*)(unsigned*);
    auto version = reinterpret_cast<GetVersion>(vkGetInstanceProcAddr(nullptr, "vkEnumerateInstanceVersion"));
    if (!version || version(&count) || !(count >> 22)) return 20;
    if (vkEnumerateInstanceExtensionProperties(nullptr, &count, nullptr) || count) return 21;
    if (vkEnumerateInstanceLayerProperties(&count, nullptr)) return 22;
    if (vkCreateInstance(&info, nullptr, &instance) || !instance) return 23;
    using Enumerate = int (*)(void*, unsigned*, void**);
    auto enumerate = reinterpret_cast<Enumerate>(vkGetInstanceProcAddr(instance, "vkEnumeratePhysicalDevices"));
    if (!enumerate || enumerate(instance, &count, nullptr) || !count) return 24;
    count = 0;
    if (enumerate(instance, &count, &adapter) != 5 || count) return 25;
    count = 1;
    auto result = vkEnumeratePhysicalDevices(instance, &count, &adapter);
    if ((result != 0 && result != 5) || count != 1 || !adapter) return 26;
    auto first = adapter;
    if (enumerate(instance, &count, &adapter) != result || first != adapter) return 27;
    using GetQueues = void (*)(void*, unsigned*, QueueFamily*);
    auto get_queues = reinterpret_cast<GetQueues>(
        vkGetInstanceProcAddr(instance, "vkGetPhysicalDeviceQueueFamilyProperties"));
    if (!get_queues) return 30;
    get_queues(adapter, &count, nullptr);
    if (!count) return 31;
    count = count < 16 ? count : 16;
    get_queues(adapter, &count, queues);
    bool graphics = false;
    for (unsigned i = 0; i < count; ++i)
        graphics |= (queues[i].flags & 1) && queues[i].count;
    if (!graphics) return 32;
    if (vkGetInstanceProcAddr(instance, "vkCreateDevice")) return 28;
    vkDestroyInstance(instance, nullptr);
    if (enumerate(instance, &count, &adapter) != -3) return 29;
    count = 123;
    get_queues(adapter, &count, nullptr);
    if (count != 123) return 33;
    return 0;
}
