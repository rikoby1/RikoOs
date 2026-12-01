// Independently linked test of the documented DirectStorage calls and the known x64 ABI.
#include <stdint.h>
#ifdef RIKO_STORAGE_GPU
#define WIN32_LEAN_AND_MEAN
#define CINTERFACE
#include <d3d12.h>
#endif

struct Guid {
    uint32_t a;
    uint16_t b, c;
    uint8_t d[8];
};

static const Guid factory_id{0x62959d11, 0xd45f, 0x4884, {0xa0, 0xa3, 0xf7, 0x86, 0x2e, 0xa2, 0x43, 0xae}};
static const Guid file_id{0x43704f9f, 0x27c6, 0x4a9f, {0x88, 0x15, 0xd1, 0x65, 0x27, 0x89, 0x4d, 0xf4}};
static const Guid queue_id{0x3c02cb0c, 0xc050, 0x4195, {0x99, 0xa1, 0xa1, 0xce, 0x94, 0xba, 0x33, 0xc5}};
static const Guid status_id{0xcd66d752, 0x2786, 0x44f7, {0x90, 0x70, 0xe2, 0xa6, 0xfd, 0xad, 0x3f, 0x1b}};

struct Object {
    void** methods;
    template<class Signature> Signature slot(unsigned index) const {
        return reinterpret_cast<Signature>(methods[index]);
    }
    unsigned release() { return slot<unsigned (*)(Object*)>(2)(this); }
};
struct QueueDesc {
    uint64_t source;
    uint16_t capacity;
    int8_t priority;
    const char* name;
    uint64_t options;
};
struct Request {
    uint64_t options;
    char* destination;
    uint64_t page_offset;
    uint32_t capacity;
    Object* source;
    uint64_t file_offset;
    uint32_t bytes;
    uint32_t intermediate;
    uint64_t tag;
    const char* name;
};
static_assert(sizeof(QueueDesc) == 32 && sizeof(Request) == 72);

extern "C" __declspec(dllimport) unsigned DStorageGetFactory(const Guid&, Object**);

// Keep this regression on PE linkers that otherwise merge zero-fill globals into .data.
#ifdef _MSC_VER
#pragma bss_seg(push, ".rkzero")
#endif
static Object *factory, *again, *file_a, *file_b, *queue_a, *queue_b, *status;
#ifdef _MSC_VER
#pragma bss_seg(pop)
#endif
static const QueueDesc description{0, 4, 0, nullptr, 1};
static char result_a[4] = {1, 1, 1, 1};
static char result_b[4] = {2, 2, 2, 2};
static char canceled[4] = {3, 3, 3, 3};
static Request a{0, result_a, 0, 4, nullptr, 1, 4, 0, 1, nullptr};
static Request b{0, result_b, 0, 4, nullptr, 2, 4, 0, 2, nullptr};
static Request discard{0, canceled, 0, 4, nullptr, 0, 4, 0, 3, nullptr};
static char decoded[64];
static Request compressed{1, decoded, 0, 64, nullptr, 0, 15, 0, 4, nullptr};

#ifdef RIKO_STORAGE_GPU
static const GUID device_id{0x189819f1, 0x1db6, 0x4b57, {0xbe, 0x54, 0x18, 0x21, 0x33, 0x9b, 0x85, 0xf7}};
static const GUID queue_id_gpu{0x0ec870a6, 0x5d7e, 0x4c22, {0x8c, 0xfc, 0x5b, 0xaa, 0xe0, 0x76, 0x16, 0xed}};
static const GUID allocator_id{0x6102dee4, 0xaf59, 0x4b09, {0xb9, 0x99, 0xb4, 0x4d, 0x73, 0xf0, 0x9b, 0x24}};
static const GUID list_id{0x5b160d0f, 0xac1b, 0x4185, {0x8b, 0xa8, 0xb3, 0xae, 0x42, 0xa5, 0xa4, 0x55}};
static const GUID resource_id{0x696442be, 0xa72e, 0x4059, {0xbc, 0x79, 0x5b, 0x5c, 0x98, 0x04, 0x0f, 0xad}};
static const D3D12_COMMAND_QUEUE_DESC direct{D3D12_COMMAND_LIST_TYPE_DIRECT, 0, D3D12_COMMAND_QUEUE_FLAG_NONE, 0};
static const D3D12_HEAP_PROPERTIES upload{D3D12_HEAP_TYPE_UPLOAD, D3D12_CPU_PAGE_PROPERTY_UNKNOWN,
                                        D3D12_MEMORY_POOL_UNKNOWN, 1, 1};
static const D3D12_HEAP_PROPERTIES readback{D3D12_HEAP_TYPE_READBACK, D3D12_CPU_PAGE_PROPERTY_UNKNOWN,
                                          D3D12_MEMORY_POOL_UNKNOWN, 1, 1};
static const D3D12_RESOURCE_DESC buffer{D3D12_RESOURCE_DIMENSION_BUFFER, 0, 64, 1, 1, 1,
    DXGI_FORMAT_UNKNOWN, {1, 0}, D3D12_TEXTURE_LAYOUT_ROW_MAJOR, D3D12_RESOURCE_FLAG_NONE};
static void *device_out, *queue_out, *upload_out, *readback_out, *allocator_out, *list_out, *mapping;
static ID3D12CommandList* lists[1];

static unsigned gpu_round_trip() {
    if (D3D12CreateDevice(nullptr, D3D_FEATURE_LEVEL_11_0, device_id, &device_out)) return 30;
    auto device = static_cast<ID3D12Device*>(device_out);
    if (device->lpVtbl->CreateCommandQueue(device, &direct, queue_id_gpu, &queue_out)) return 31;
    auto queue = static_cast<ID3D12CommandQueue*>(queue_out);
    if (device->lpVtbl->CreateCommittedResource(device, &upload, D3D12_HEAP_FLAG_NONE, &buffer,
          D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, resource_id, &upload_out) ||
        device->lpVtbl->CreateCommittedResource(device, &readback, D3D12_HEAP_FLAG_NONE, &buffer,
          D3D12_RESOURCE_STATE_COPY_DEST, nullptr, resource_id, &readback_out)) return 32;
    auto src = static_cast<ID3D12Resource*>(upload_out);
    auto dst = static_cast<ID3D12Resource*>(readback_out);
    if (src->lpVtbl->Map(src, 0, nullptr, &mapping)) return 33;
    compressed.destination = static_cast<char*>(mapping);
    auto enqueue = queue_a->slot<void (*)(Object*, const Request*)>(3);
    auto mark = queue_a->slot<void (*)(Object*, Object*, unsigned)>(4);
    auto submit = queue_a->slot<void (*)(Object*)>(6);
    auto result = status->slot<unsigned (*)(Object*, unsigned)>(4);
    enqueue(queue_a, &compressed);
    mark(queue_a, status, 1);
    submit(queue_a);
    if (result(status, 1)) return 34;
    enqueue(queue_a, &compressed);
    mark(queue_a, status, 1);
    src->lpVtbl->Unmap(src, 0, nullptr);
    if (src->lpVtbl->Map(src, 0, nullptr, &mapping)) return 35;
    *static_cast<volatile unsigned*>(mapping) = 0x12345678;
    submit(queue_a);
    if (result(status, 1) != 0x80070057 || *static_cast<volatile unsigned*>(mapping) != 0x12345678) return 36;
    *static_cast<volatile unsigned*>(mapping) = 0x4f4b4952;
    src->lpVtbl->Unmap(src, 0, nullptr);
    if (device->lpVtbl->CreateCommandAllocator(device, D3D12_COMMAND_LIST_TYPE_DIRECT, allocator_id, &allocator_out))
        return 37;
    auto allocator = static_cast<ID3D12CommandAllocator*>(allocator_out);
    if (device->lpVtbl->CreateCommandList(device, 0, D3D12_COMMAND_LIST_TYPE_DIRECT, allocator, nullptr, list_id,
                                         &list_out)) return 38;
    auto list = static_cast<ID3D12GraphicsCommandList*>(list_out);
    list->lpVtbl->CopyBufferRegion(list, dst, 0, src, 0, 64);
    if (list->lpVtbl->Close(list)) return 39;
    lists[0] = reinterpret_cast<ID3D12CommandList*>(list);
    queue->lpVtbl->ExecuteCommandLists(queue, 1, lists);
    if (device->lpVtbl->GetDeviceRemovedReason(device) || dst->lpVtbl->Map(dst, 0, nullptr, &mapping)) return 40;
    for (unsigned at = 0; at < 16; ++at)
        if (static_cast<volatile unsigned*>(mapping)[at] != 0x4f4b4952) return 41;
    dst->lpVtbl->Unmap(dst, 0, nullptr);
    list->lpVtbl->Release(list);
    allocator->lpVtbl->Release(allocator);
    src->lpVtbl->Release(src);
    dst->lpVtbl->Release(dst);
    queue->lpVtbl->Release(queue);
    device->lpVtbl->Release(device);
    return 0;
}
#endif

extern "C" unsigned riko_entry() {
    auto read_only_output = reinterpret_cast<Object**>(const_cast<Guid*>(&factory_id));
    if (DStorageGetFactory(factory_id, read_only_output) != 0x80070057 ||
        factory_id.a != 0x62959d11) return 26;
    if (DStorageGetFactory(factory_id, &factory) || DStorageGetFactory(factory_id, &again) || factory != again ||
        again->release() != 1) return 10;
    if (factory->slot<unsigned (*)(Object*, unsigned)>(8)(factory, 16u << 20)) return 11;
    const auto open = factory->slot<unsigned (*)(Object*, const wchar_t*, const Guid&, Object**)>(4);
    if (open(factory, L"D:\\alpha.bin", file_id, &file_a) ||
        open(factory, L"D:\\nested\\beta.bin", file_id, &file_b)) return 12;
    if (open(factory, L"D:\\..\\outside.bin", file_id, &again) != 0x80070057 || again) return 13;
    const auto create_queue = factory->slot<unsigned (*)(Object*, const QueueDesc*, const Guid&, Object**)>(10);
    if (factory->slot<unsigned (*)(Object*, const QueueDesc*, const Guid&, Object**)>(3)(
            factory, &description, queue_id, &again) != 0x80004001 || again) return 25;
    if (create_queue(factory, &description, queue_id, &queue_a) ||
        create_queue(factory, &description, queue_id, &queue_b) || queue_a == queue_b) return 14;
    if (factory->slot<unsigned (*)(Object*, unsigned, const char*, const Guid&, Object**)>(5)(
            factory, 2, nullptr, status_id, &status)) return 15;
    a.source = discard.source = file_a;
    b.source = file_b;
    using Enqueue = void (*)(Object*, const Request*);
    queue_a->slot<Enqueue>(3)(queue_a, &a);
    queue_a->slot<Enqueue>(3)(queue_a, &discard);
    queue_b->slot<Enqueue>(3)(queue_b, &b);
    queue_a->slot<void (*)(Object*, uint64_t, uint64_t)>(7)(queue_a, UINT64_MAX, 3);
    using Mark = void (*)(Object*, Object*, unsigned);
    queue_a->slot<Mark>(4)(queue_a, status, 0);
    queue_b->slot<Mark>(4)(queue_b, status, 1);
    using Complete = bool (*)(Object*, unsigned);
    using Result = unsigned (*)(Object*, unsigned);
    if (status->slot<Complete>(3)(status, 0) || status->slot<Complete>(3)(status, 1) || result_a[0] != 1) return 16;
    if (file_a->release() || file_b->release()) return 17;
    queue_b->slot<void (*)(Object*)>(6)(queue_b);
    if (status->slot<Complete>(3)(status, 0) || !status->slot<Complete>(3)(status, 1) ||
        status->slot<Result>(4)(status, 1)) return 18;
    queue_a->slot<void (*)(Object*)>(6)(queue_a);
    if (!status->slot<Complete>(3)(status, 0) || status->slot<Result>(4)(status, 0)) return 19;
    if (result_a[0] != 'b' || result_a[3] != 'e' || result_b[0] != '3' || result_b[3] != '6' ||
        canceled[0] != 3 || canceled[3] != 3) return 20;
    if (open(factory, L"D:\\alpha.bin", file_id, &file_a)) return 22;
    discard.source = file_a;
    discard.file_offset = 6;
    queue_a->slot<Enqueue>(3)(queue_a, &discard);
    queue_a->slot<Mark>(4)(queue_a, status, 0);
    if (status->slot<Complete>(3)(status, 0) || file_a->release()) return 23;
    queue_a->slot<void (*)(Object*)>(6)(queue_a);
    if (!status->slot<Complete>(3)(status, 0) || status->slot<Result>(4)(status, 0) != 0x8007000d ||
        canceled[0] != 3 || canceled[3] != 3) return 24;
    if (open(factory, L"D:\\compressed.bin", file_id, &file_a)) return 27;
    compressed.source = file_a;
    queue_a->slot<Enqueue>(3)(queue_a, &compressed);
    queue_a->slot<Mark>(4)(queue_a, status, 0);
    queue_a->slot<void (*)(Object*)>(6)(queue_a);
    if (status->slot<Result>(4)(status, 0) || decoded[0] != 'R' || decoded[63] != 'O') return 28;
#ifdef RIKO_STORAGE_GPU
    if (const auto error = gpu_round_trip()) return error;
#endif
    if (file_a->release()) return 29;
    if (open(factory, L"D:\\corrupt.bin", file_id, &file_a)) return 42;
    compressed.source = file_a;
    compressed.destination = decoded;
    decoded[0] = '!';
    queue_a->slot<Enqueue>(3)(queue_a, &compressed);
    queue_a->slot<Mark>(4)(queue_a, status, 0);
    queue_a->slot<void (*)(Object*)>(6)(queue_a);
    if (status->slot<Result>(4)(status, 0) != 0x8007000d || decoded[0] != '!' || file_a->release()) return 43;
    if (queue_a->release() || queue_b->release() || status->release() || factory->release()) return 21;
    return 0;
}
