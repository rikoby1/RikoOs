#define WIN32_LEAN_AND_MEAN
#define CINTERFACE
#define WIDL_EXPLICIT_AGGREGATE_RETURNS
#include <d3d12.h>
#include <stdint.h>
#ifdef RIKO_DETILED_SURFACE
#include "detiled_surface.h"
#endif
#ifdef RIKO_ROOT_TABLES
#include "descriptor_root.h"
static const GUID root_id{0xc54a6b66, 0x72df, 0x4ee8, {0x8b, 0xe5, 0xa9, 0x46, 0xa1, 0x42, 0x92, 0x14}};
static void* descriptor_root_out;
#endif
#ifdef RIKO_DXGI_PROBE
#include <dxgi1_3.h>
#endif
#ifdef RIKO_D3D12_PRESENT
#include "../../runtime/riko_app.h"
#endif

static const GUID device_id = {0x189819f1, 0x1db6, 0x4b57, {0xbe, 0x54, 0x18, 0x21, 0x33, 0x9b, 0x85, 0xf7}};
static const GUID queue_id = {0x0ec870a6, 0x5d7e, 0x4c22, {0x8c, 0xfc, 0x5b, 0xaa, 0xe0, 0x76, 0x16, 0xed}};
static const GUID resource_id = {0x696442be, 0xa72e, 0x4059, {0xbc, 0x79, 0x5b, 0x5c, 0x98, 0x04, 0x0f, 0xad}};
static const GUID allocator_id = {0x6102dee4, 0xaf59, 0x4b09, {0xb9, 0x99, 0xb4, 0x4d, 0x73, 0xf0, 0x9b, 0x24}};
static const GUID list_id = {0x5b160d0f, 0xac1b, 0x4185, {0x8b, 0xa8, 0xb3, 0xae, 0x42, 0xa5, 0xa4, 0x55}};
static const GUID fence_id = {0x0a753dcf, 0xc4d8, 0x4b91, {0xad, 0xf6, 0xbe, 0x5a, 0x60, 0xd9, 0x5a, 0x76}};
static const GUID heap_id = {0x8efb471d, 0x616c, 0x4f49, {0x90, 0xf7, 0x12, 0x7b, 0xb7, 0x63, 0xfa, 0x51}};
static const GUID* volatile anchored_device_id = &device_id;
static const D3D12_COMMAND_QUEUE_DESC direct = {D3D12_COMMAND_LIST_TYPE_DIRECT, 0, D3D12_COMMAND_QUEUE_FLAG_NONE, 0};
static const D3D12_COMMAND_QUEUE_DESC compute = {D3D12_COMMAND_LIST_TYPE_COMPUTE, 0, D3D12_COMMAND_QUEUE_FLAG_NONE, 0};
static const D3D12_HEAP_PROPERTIES upload = {D3D12_HEAP_TYPE_UPLOAD, D3D12_CPU_PAGE_PROPERTY_UNKNOWN,
                                           D3D12_MEMORY_POOL_UNKNOWN, 1, 1};
static const D3D12_HEAP_PROPERTIES local = {D3D12_HEAP_TYPE_DEFAULT, D3D12_CPU_PAGE_PROPERTY_UNKNOWN,
                                          D3D12_MEMORY_POOL_UNKNOWN, 1, 1};
static const D3D12_HEAP_PROPERTIES readback = {D3D12_HEAP_TYPE_READBACK, D3D12_CPU_PAGE_PROPERTY_UNKNOWN,
                                             D3D12_MEMORY_POOL_UNKNOWN, 1, 1};
static const D3D12_RESOURCE_DESC buffer = {D3D12_RESOURCE_DIMENSION_BUFFER, 0, 16384, 1, 1, 1,
                                          DXGI_FORMAT_UNKNOWN, {1, 0}, D3D12_TEXTURE_LAYOUT_ROW_MAJOR,
                                          D3D12_RESOURCE_FLAG_NONE};
static const D3D12_RESOURCE_DESC target = {D3D12_RESOURCE_DIMENSION_TEXTURE2D, 0, 64, 19, 1, 1,
                                          DXGI_FORMAT_R8G8B8A8_UNORM, {1, 0}, D3D12_TEXTURE_LAYOUT_UNKNOWN,
                                          D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET};
static const D3D12_RESOURCE_DESC sampled_target = {D3D12_RESOURCE_DIMENSION_TEXTURE2D, 0, 64, 19, 1, 1,
                                          DXGI_FORMAT_R8G8B8A8_UNORM, {1, 0}, D3D12_TEXTURE_LAYOUT_UNKNOWN,
                                          D3D12_RESOURCE_FLAG_NONE};
static const D3D12_DESCRIPTOR_HEAP_DESC descriptors = {D3D12_DESCRIPTOR_HEAP_TYPE_RTV, 2, D3D12_DESCRIPTOR_HEAP_FLAG_NONE, 0};
static const float clear_color[] = {1.0f, 0.0f, 1.0f, 1.0f};
static const D3D12_RANGE empty_range = {0, 0};
static const D3D12_RANGE invalid_range = {0, 16385};
static D3D12_HEAP_PROPERTIES actual_heap = {D3D12_HEAP_TYPE_DEFAULT, D3D12_CPU_PAGE_PROPERTY_UNKNOWN,
                                           D3D12_MEMORY_POOL_UNKNOWN, 7, 7};
static D3D12_HEAP_FLAGS actual_flags = D3D12_HEAP_FLAG_SHARED;
static void* primary = reinterpret_cast<void*>(1);
static void* queue_out = reinterpret_cast<void*>(1);
static void* resource_out = reinterpret_cast<void*>(1);
static void* first = reinterpret_cast<void*>(1);
static void* second = reinterpret_cast<void*>(1);
static void* queried = reinterpret_cast<void*>(1);
#ifdef RIKO_DXGI_PROBE
static void* factory_out;
#endif

// Keep this regression on PE linkers that otherwise merge zero-fill globals into .data.
#ifdef _MSC_VER
#pragma bss_seg(push, ".rkzero")
#endif
static void* allocator_out;
static void* list_out;
static void* fence_out;
static void* readback_out;
static void* heap_out;
static void* texture_out;
static void* sampled_out;
static ID3D12CommandList* lists[1];
static D3D12_CPU_DESCRIPTOR_HANDLE handle_start;
static D3D12_CPU_DESCRIPTOR_HANDLE resource_cpu, sampler_cpu;
static D3D12_GPU_DESCRIPTOR_HANDLE resource_handle, sampler_handle, rtv_gpu_handle;
static ID3D12DescriptorHeap* shader_heaps[2];
static D3D12_RESOURCE_BARRIER transition = {};
static D3D12_TEXTURE_COPY_LOCATION source_image = {};
static D3D12_TEXTURE_COPY_LOCATION target_buffer = {};
static D3D12_TEXTURE_COPY_LOCATION upload_buffer = {};
#ifdef _MSC_VER
#pragma bss_seg(pop)
#endif

static bool bind_shader_heaps(ID3D12Device* device, ID3D12GraphicsCommandList* list, ID3D12Resource* texture) {
    static const D3D12_DESCRIPTOR_HEAP_DESC resources{
        D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV, 4, D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE, 0};
    static const D3D12_DESCRIPTOR_HEAP_DESC samplers{
        D3D12_DESCRIPTOR_HEAP_TYPE_SAMPLER, 2, D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE, 0};
    static const D3D12_SAMPLER_DESC point_clamp{
        D3D12_FILTER_MIN_MAG_MIP_POINT, D3D12_TEXTURE_ADDRESS_MODE_CLAMP,
        D3D12_TEXTURE_ADDRESS_MODE_CLAMP, D3D12_TEXTURE_ADDRESS_MODE_CLAMP,
        0, 1, D3D12_COMPARISON_FUNC_NEVER, {0, 0, 0, 0}, 0, 0};
    if (device->lpVtbl->CreateDescriptorHeap(device, &resources, heap_id,
                                            reinterpret_cast<void**>(&shader_heaps[0])) ||
        device->lpVtbl->CreateDescriptorHeap(device, &samplers, heap_id,
                                            reinterpret_cast<void**>(&shader_heaps[1])))
        return false;
    auto srv = shader_heaps[0];
    auto sampler = shader_heaps[1];
    srv->lpVtbl->GetCPUDescriptorHandleForHeapStart(srv, &resource_cpu);
    sampler->lpVtbl->GetCPUDescriptorHandleForHeapStart(sampler, &sampler_cpu);
    device->lpVtbl->CreateShaderResourceView(device, texture, nullptr, resource_cpu);
    device->lpVtbl->CreateSampler(device, &point_clamp, sampler_cpu);
    srv->lpVtbl->GetGPUDescriptorHandleForHeapStart(srv, &resource_handle);
    sampler->lpVtbl->GetGPUDescriptorHandleForHeapStart(sampler, &sampler_handle);
    if (!resource_handle.ptr || !sampler_handle.ptr || resource_handle.ptr == sampler_handle.ptr ||
        !device->lpVtbl->GetDescriptorHandleIncrementSize(device, resources.Type) ||
        !device->lpVtbl->GetDescriptorHandleIncrementSize(device, samplers.Type))
        return false;
    list->lpVtbl->SetDescriptorHeaps(list, 2, shader_heaps);
#ifdef RIKO_ROOT_TABLES
    if (device->lpVtbl->CreateRootSignature(device, 0, descriptor_root, sizeof(descriptor_root),
                                           root_id, &descriptor_root_out)) return false;
    auto root = static_cast<ID3D12RootSignature*>(descriptor_root_out);
    list->lpVtbl->SetGraphicsRootSignature(list, root);
    list->lpVtbl->SetGraphicsRootDescriptorTable(list, 1, resource_handle);
    list->lpVtbl->SetGraphicsRootDescriptorTable(list, 2, sampler_handle);
    root->lpVtbl->Release(root);
#endif
    list->lpVtbl->SetDescriptorHeaps(list, 0, nullptr);
    return srv->lpVtbl->Release(srv) == 0 && sampler->lpVtbl->Release(sampler) == 0;
}

static unsigned upload_value(unsigned pixel) {
#ifdef RIKO_DETILED_SURFACE
    return detiled_surface[pixel];
#else
    return 0xff000000u | pixel * 17;
#endif
}

extern "C" unsigned riko_entry() {
#ifdef RIKO_DXGI_PROBE
    return static_cast<unsigned>(CreateDXGIFactory2(0, *anchored_device_id, &factory_out));
#endif
    if (D3D12CreateDevice(nullptr, D3D_FEATURE_LEVEL_12_0, *anchored_device_id, &primary)
            != E_NOTIMPL || primary) return 10;
    if (D3D12CreateDevice(nullptr, D3D_FEATURE_LEVEL_11_0, *anchored_device_id, &primary)
            != S_OK || !primary) return 11;
    auto device = static_cast<ID3D12Device*>(primary);
    if (device->lpVtbl->GetNodeCount(device) != 1) return 12;
    if (device->lpVtbl->CreateCommandQueue(device, &compute, queue_id, &queue_out)
            != E_NOTIMPL || queue_out) return 13;
    if (device->lpVtbl->CreateCommandQueue(device, &direct, queue_id, &queue_out)
            != S_OK || !queue_out) return 14;
    auto queue = static_cast<ID3D12CommandQueue*>(queue_out);
    if (queue->lpVtbl->GetDevice(queue, device_id, &queried) != S_OK || queried != primary) return 15;
    if (static_cast<ID3D12Device*>(queried)->lpVtbl->Release(device) != 2) return 16;
    if (device->lpVtbl->CreateCommittedResource(device, &local, D3D12_HEAP_FLAG_NONE, &buffer,
            D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, resource_id, &resource_out)
            != E_NOTIMPL || resource_out) return 17;
    if (device->lpVtbl->CreateCommittedResource(device, &upload, D3D12_HEAP_FLAG_NONE, &buffer,
            D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, resource_id, &resource_out)
            != S_OK || !resource_out) return 18;
    auto resource = static_cast<ID3D12Resource*>(resource_out);
    if (resource->lpVtbl->GetHeapProperties(resource, &actual_heap, &actual_flags) ||
        actual_heap.Type != D3D12_HEAP_TYPE_UPLOAD || actual_flags != D3D12_HEAP_FLAG_NONE) return 19;
    if (resource->lpVtbl->Map(resource, 0, &invalid_range, &first) != E_INVALIDARG) return 20;
    if (resource->lpVtbl->Map(resource, 0, &empty_range, &first) || !first) return 21;
    if (resource->lpVtbl->Map(resource, 0, nullptr, &second) || second != first) return 22;
    static_cast<volatile unsigned*>(first)[4095] = 0xdeadbeef;
    resource->lpVtbl->Unmap(resource, 0, nullptr);
    resource->lpVtbl->Unmap(resource, 0, nullptr);
    if (resource->lpVtbl->Map(resource, 0, nullptr, &second) ||
        static_cast<volatile unsigned*>(second)[4095] != 0xdeadbeef) return 23;
    resource->lpVtbl->Unmap(resource, 0, nullptr);
    if (device->lpVtbl->CreateCommandAllocator(device, D3D12_COMMAND_LIST_TYPE_COMPUTE, allocator_id, &queried)
            != E_NOTIMPL || queried) return 24;
    if (device->lpVtbl->CreateCommandAllocator(device, D3D12_COMMAND_LIST_TYPE_DIRECT, allocator_id, &allocator_out)) return 30;
    auto allocator = static_cast<ID3D12CommandAllocator*>(allocator_out);
    if (device->lpVtbl->CreateCommandList(device, 0, D3D12_COMMAND_LIST_TYPE_DIRECT, allocator, nullptr, list_id, &list_out)) return 31;
    auto list = static_cast<ID3D12GraphicsCommandList*>(list_out);
    if (allocator->lpVtbl->Reset(allocator) != E_INVALIDARG) return 32;
    if (device->lpVtbl->CreateFence(device, 3, D3D12_FENCE_FLAG_NONE, fence_id, &fence_out)) return 33;
    auto fence = static_cast<ID3D12Fence*>(fence_out);
    if (fence->lpVtbl->GetCompletedValue(fence) != 3) return 34;
    if (queue->lpVtbl->Wait(queue, fence, 4) != E_NOTIMPL) return 35;
    if (device->lpVtbl->CreateCommittedResource(device, &readback, D3D12_HEAP_FLAG_NONE, &buffer,
            D3D12_RESOURCE_STATE_COPY_DEST, nullptr, resource_id, &readback_out)) return 36;
    auto destination = static_cast<ID3D12Resource*>(readback_out);
    list->lpVtbl->CopyBufferRegion(list, destination, 16, resource, 16380, 4);
    if (list->lpVtbl->Close(list)) return 37;
    lists[0] = reinterpret_cast<ID3D12CommandList*>(list);
    queue->lpVtbl->ExecuteCommandLists(queue, 1, lists);
    if (device->lpVtbl->GetDeviceRemovedReason(device)) return 38;
    if (queue->lpVtbl->Signal(queue, fence, 7)) return 39;
    const auto polled = fence->lpVtbl->GetCompletedValue(fence);
    if ((polled != 3 && polled != 7) || fence->lpVtbl->SetEventOnCompletion(fence, 7, nullptr) ||
        fence->lpVtbl->GetCompletedValue(fence) != 7 || queue->lpVtbl->Wait(queue, fence, 7)) return 54;
    if (destination->lpVtbl->Map(destination, 0, nullptr, &second) ||
        static_cast<volatile unsigned*>(second)[4] != 0xdeadbeef) return 40;
    destination->lpVtbl->Unmap(destination, 0, &empty_range);
    if (allocator->lpVtbl->Reset(allocator) || list->lpVtbl->Reset(list, allocator, nullptr)) return 41;
    if (device->lpVtbl->CreateCommittedResource(device, &local, D3D12_HEAP_FLAG_NONE, &target,
            D3D12_RESOURCE_STATE_RENDER_TARGET, nullptr, resource_id, &texture_out)) return 44;
    auto texture = static_cast<ID3D12Resource*>(texture_out);
    if (device->lpVtbl->CreateDescriptorHeap(device, &descriptors, heap_id, &heap_out)) return 45;
    auto heap = static_cast<ID3D12DescriptorHeap*>(heap_out);
    heap->lpVtbl->GetCPUDescriptorHandleForHeapStart(heap, &handle_start);
    heap->lpVtbl->GetGPUDescriptorHandleForHeapStart(heap, &rtv_gpu_handle);
    if (rtv_gpu_handle.ptr) return 64;
    const auto increment = device->lpVtbl->GetDescriptorHandleIncrementSize(device, D3D12_DESCRIPTOR_HEAP_TYPE_RTV);
    if (!handle_start.ptr || !increment) return 46;
    handle_start.ptr += increment;
    device->lpVtbl->CreateRenderTargetView(device, texture, nullptr, handle_start);
    list->lpVtbl->ClearRenderTargetView(list, handle_start, clear_color, 0, nullptr);
    transition.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
    transition.Transition.pResource = texture;
    transition.Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
    transition.Transition.StateBefore = D3D12_RESOURCE_STATE_RENDER_TARGET;
    transition.Transition.StateAfter = D3D12_RESOURCE_STATE_COPY_SOURCE;
    list->lpVtbl->ResourceBarrier(list, 1, &transition);
    source_image.pResource = texture;
    source_image.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
    target_buffer.pResource = destination;
    target_buffer.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
    target_buffer.PlacedFootprint.Offset = 512;
    target_buffer.PlacedFootprint.Footprint = {DXGI_FORMAT_R8G8B8A8_UNORM, 64, 19, 1, 256};
    list->lpVtbl->CopyTextureRegion(list, &target_buffer, 0, 0, 0, &source_image, nullptr);
    if (device->lpVtbl->CreateCommittedResource(device, &local, D3D12_HEAP_FLAG_NONE, &sampled_target,
            D3D12_RESOURCE_STATE_COPY_DEST, nullptr, resource_id, &sampled_out)) return 65;
    auto sampled = static_cast<ID3D12Resource*>(sampled_out);
    if (!bind_shader_heaps(device, list, sampled) || resource->lpVtbl->Map(resource, 0, &empty_range, &first))
        return 63;
    for (unsigned pixel = 0; pixel < 64 * 19; ++pixel)
        static_cast<volatile unsigned*>(first)[pixel] = upload_value(pixel);
    resource->lpVtbl->Unmap(resource, 0, nullptr);
    source_image.pResource = sampled;
    upload_buffer.pResource = resource;
    upload_buffer.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
    upload_buffer.PlacedFootprint.Footprint = target_buffer.PlacedFootprint.Footprint;
    list->lpVtbl->CopyTextureRegion(list, &source_image, 0, 0, 0, &upload_buffer, nullptr);
    transition.Transition.pResource = sampled;
    transition.Transition.StateBefore = D3D12_RESOURCE_STATE_COPY_DEST;
    list->lpVtbl->ResourceBarrier(list, 1, &transition);
    target_buffer.PlacedFootprint.Offset = 8192;
    list->lpVtbl->CopyTextureRegion(list, &target_buffer, 0, 0, 0, &source_image, nullptr);
    if (list->lpVtbl->Close(list)) return 47;
    queue->lpVtbl->ExecuteCommandLists(queue, 1, lists);
    if (device->lpVtbl->GetDeviceRemovedReason(device) || queue->lpVtbl->Signal(queue, fence, 8) ||
        queue->lpVtbl->Signal(queue, fence, 11) || fence->lpVtbl->SetEventOnCompletion(fence, 11, nullptr) ||
        fence->lpVtbl->GetCompletedValue(fence) != 11) return 48;
    if (destination->lpVtbl->Map(destination, 0, nullptr, &second)) return 49;
    const auto image = static_cast<volatile unsigned char*>(second) + 512;
    for (unsigned y = 0; y < 19; ++y)
        for (unsigned x = 0; x < 64; ++x)
            if (*reinterpret_cast<volatile unsigned*>(image + y * 256 + x * 4) != 0xffff00ff) return 50;
    const auto upload_pixels = static_cast<volatile unsigned*>(second) + 8192 / sizeof(unsigned);
    for (unsigned pixel = 0; pixel < 64 * 19; ++pixel)
        if (upload_pixels[pixel] != upload_value(pixel)) return 66;
#ifdef RIKO_D3D12_PRESENT
    const auto handle = reinterpret_cast<unsigned long long>(destination);
    if (RikoAppCall(RIKO_PRESENT_D3D12_RGBA, handle, 64, 19, 512) != 0x80070057) return 27;
#endif
    destination->lpVtbl->Unmap(destination, 0, &empty_range);
#ifdef RIKO_D3D12_PRESENT
    if (RikoAppCall(RIKO_PRESENT_D3D12_RGBA, handle, 64, 19, 16384) != 0x80070057) return 28;
    if (RikoAppCall(RIKO_PRESENT_D3D12_RGBA, handle, 64, 19, 512)) return 29;
#endif
    if (heap->lpVtbl->Release(heap) || texture->lpVtbl->Release(texture) || sampled->lpVtbl->Release(sampled)) return 51;
    if (allocator->lpVtbl->Reset(allocator) || list->lpVtbl->Reset(list, allocator, nullptr)) return 52;
    list->lpVtbl->CopyBufferRegion(list, destination, 16384, resource, 0, 4);
    if (list->lpVtbl->Close(list) != E_INVALIDARG) return 42;
    queue->lpVtbl->ExecuteCommandLists(queue, 1, lists);
    if (static_cast<unsigned>(device->lpVtbl->GetDeviceRemovedReason(device)) != 0x887a0005 ||
        fence->lpVtbl->GetCompletedValue(fence) != UINT64_MAX) return 53;
    if (destination->lpVtbl->Release(destination) || fence->lpVtbl->Release(fence) ||
        list->lpVtbl->Release(list) || allocator->lpVtbl->Release(allocator)) return 43;
    if (device->lpVtbl->Release(device) != 2 || resource->lpVtbl->Release(resource) ||
        queue->lpVtbl->Release(queue)) return 25;
    return 0;
}
