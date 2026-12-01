#define WIN32_LEAN_AND_MEAN
#define CINTERFACE
#define WIDL_EXPLICIT_AGGREGATE_RETURNS
#include <d3d12.h>
#include <dxgi1_4.h>
#include <stddef.h>
#ifdef RIKO_D3D12_DXIL
#include "d3d12_draw_dxil.h"
#elif defined(RIKO_D3D12_DRAW)
#include "d3d12_draw_bytecode.h"
#endif
#ifdef RIKO_D3D12_BCPACK
#include "bcpack_texture.h"
#endif

static const GUID factory_id{0x50c83a1c, 0xe072, 0x4c48, {0x87, 0xb0, 0x36, 0x30, 0xfa, 0x36, 0xa6, 0xd0}};
static const GUID chain_id{0x94d99bdb, 0xf1f8, 0x4ab0, {0xb2, 0x36, 0x7d, 0xa0, 0x17, 0x0e, 0xda, 0xb1}};
static const GUID device_id{0x189819f1, 0x1db6, 0x4b57, {0xbe, 0x54, 0x18, 0x21, 0x33, 0x9b, 0x85, 0xf7}};
static const GUID queue_id{0x0ec870a6, 0x5d7e, 0x4c22, {0x8c, 0xfc, 0x5b, 0xaa, 0xe0, 0x76, 0x16, 0xed}};
static const GUID resource_id{0x696442be, 0xa72e, 0x4059, {0xbc, 0x79, 0x5b, 0x5c, 0x98, 0x04, 0x0f, 0xad}};
static const GUID allocator_id{0x6102dee4, 0xaf59, 0x4b09, {0xb9, 0x99, 0xb4, 0x4d, 0x73, 0xf0, 0x9b, 0x24}};
static const GUID list_id{0x5b160d0f, 0xac1b, 0x4185, {0x8b, 0xa8, 0xb3, 0xae, 0x42, 0xa5, 0xa4, 0x55}};
static const GUID heap_id{0x8efb471d, 0x616c, 0x4f49, {0x90, 0xf7, 0x12, 0x7b, 0xb7, 0x63, 0xfa, 0x51}};
static const GUID* volatile reference_factory = &factory_id;
static const D3D12_COMMAND_QUEUE_DESC direct{D3D12_COMMAND_LIST_TYPE_DIRECT, 0, D3D12_COMMAND_QUEUE_FLAG_NONE, 0};
static const DXGI_SWAP_CHAIN_DESC1 desc{320, 180, DXGI_FORMAT_R8G8B8A8_UNORM, FALSE, {1, 0},
    DXGI_USAGE_RENDER_TARGET_OUTPUT, 2, DXGI_SCALING_STRETCH, DXGI_SWAP_EFFECT_FLIP_DISCARD,
    DXGI_ALPHA_MODE_UNSPECIFIED, 0};
static const D3D12_DESCRIPTOR_HEAP_DESC rtv{D3D12_DESCRIPTOR_HEAP_TYPE_RTV, 2, D3D12_DESCRIPTOR_HEAP_FLAG_NONE, 0};
static const float colors[2][4]{{0.0f, 0.4f, 1.0f, 1.0f}, {1.0f, 0.2f, 0.0f, 1.0f}};

static void *factory_out, *device_out, *queue_out, *chain_out, *texture_out, *heap_out, *allocator_out, *list_out;
static IDXGISwapChain1* base_chain;
static D3D12_CPU_DESCRIPTOR_HANDLE handle;
static D3D12_RESOURCE_BARRIER barrier;
static ID3D12CommandList* commands[1];
static DXGI_SWAP_CHAIN_DESC1 actual;
static HWND actual_window;
static unsigned count;

#ifdef RIKO_D3D12_DRAW
static_assert(sizeof(D3D12_GRAPHICS_PIPELINE_STATE_DESC) == 656);
static_assert(offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, SampleMask) == 448);
static_assert(offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, RasterizerState) == 452);
static_assert(offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, DepthStencilState) == 496);
static_assert(offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, InputLayout) == 552);
static_assert(offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, PrimitiveTopologyType) == 572);
static_assert(offsetof(D3D12_GRAPHICS_PIPELINE_STATE_DESC, CachedPSO) == 632);
static const GUID root_id{0xc54a6b66, 0x72df, 0x4ee8, {0x8b, 0xe5, 0xa9, 0x46, 0xa1, 0x42, 0x92, 0x14}};
static const GUID pipeline_id{0x765a30f3, 0xf624, 0x4c6f, {0xa8, 0x28, 0xac, 0xe9, 0x48, 0x62, 0x24, 0x45}};
static const GUID fence_id{0x0a753dcf, 0xc4d8, 0x4b91, {0xad, 0xf6, 0xbe, 0x5a, 0x60, 0xd9, 0x5a, 0x76}};
static const D3D12_HEAP_PROPERTIES readback{D3D12_HEAP_TYPE_READBACK, D3D12_CPU_PAGE_PROPERTY_UNKNOWN,
                                          D3D12_MEMORY_POOL_UNKNOWN, 1, 1};
static const D3D12_RESOURCE_DESC pixels{D3D12_RESOURCE_DIMENSION_BUFFER, 0, 320 * 180 * 4, 1, 1, 1,
    DXGI_FORMAT_UNKNOWN, {1, 0}, D3D12_TEXTURE_LAYOUT_ROW_MAJOR, D3D12_RESOURCE_FLAG_NONE};
static const D3D12_VIEWPORT viewport{0, 0, 320, 180, 0, 1};
static const D3D12_RECT scissor{0, 0, 320, 180};
static const float scene[4][4]{{-.75f, -.75f, .5f, 1.f}, {.75f, -.75f, .5f, 1.f},
    {0.f, .75f, .5f, 1.f}, {0, 0, 0, 1}};
static const float paint[2][4]{{1, 0, 1, 1}, {0, 1, 0, 1}};
static const float background[4]{0, 0, 0, 1};
static void *root_out, *pipeline_out, *pixels_out, *mapping, *fence_out;
static HANDLE fence_event;
static D3D12_GRAPHICS_PIPELINE_STATE_DESC pipeline_desc;
static D3D12_TEXTURE_COPY_LOCATION source_image, target_buffer;

#ifdef RIKO_D3D12_SAMPLED
static void *sample_out, *staging_out;
static ID3D12DescriptorHeap* sample_heaps[2];
static D3D12_CPU_DESCRIPTOR_HANDLE srv_cpu, sampler_cpu;
static D3D12_GPU_DESCRIPTOR_HANDLE srv_gpu, sampler_gpu;
static D3D12_TEXTURE_COPY_LOCATION sample_image, sample_bytes;
static D3D12_RESOURCE_BARRIER sample_barrier;

static unsigned setup_sample(ID3D12Device* device) {
#ifdef RIKO_D3D12_BCPACK
    constexpr unsigned sample_width = 4, sample_height = 4;
#else
    constexpr unsigned sample_width = 2, sample_height = 1;
#endif
    static const D3D12_HEAP_PROPERTIES local{D3D12_HEAP_TYPE_DEFAULT, D3D12_CPU_PAGE_PROPERTY_UNKNOWN,
                                            D3D12_MEMORY_POOL_UNKNOWN, 1, 1};
    static const D3D12_HEAP_PROPERTIES upload{D3D12_HEAP_TYPE_UPLOAD, D3D12_CPU_PAGE_PROPERTY_UNKNOWN,
                                             D3D12_MEMORY_POOL_UNKNOWN, 1, 1};
    static const D3D12_RESOURCE_DESC tex{D3D12_RESOURCE_DIMENSION_TEXTURE2D, 0, sample_width, sample_height, 1, 1,
        DXGI_FORMAT_R8G8B8A8_UNORM, {1, 0}, D3D12_TEXTURE_LAYOUT_UNKNOWN, D3D12_RESOURCE_FLAG_NONE};
    static const D3D12_RESOURCE_DESC bytes{D3D12_RESOURCE_DIMENSION_BUFFER, 0, 256 * sample_height, 1, 1, 1,
        DXGI_FORMAT_UNKNOWN, {1, 0}, D3D12_TEXTURE_LAYOUT_ROW_MAJOR, D3D12_RESOURCE_FLAG_NONE};
    static const D3D12_DESCRIPTOR_HEAP_DESC srv{D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV, 1,
        D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE, 0};
    static const D3D12_DESCRIPTOR_HEAP_DESC sampler{D3D12_DESCRIPTOR_HEAP_TYPE_SAMPLER, 1,
        D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE, 0};
    static const D3D12_SAMPLER_DESC point{D3D12_FILTER_MIN_MAG_MIP_POINT, D3D12_TEXTURE_ADDRESS_MODE_CLAMP,
        D3D12_TEXTURE_ADDRESS_MODE_CLAMP, D3D12_TEXTURE_ADDRESS_MODE_CLAMP,
        0, 1, D3D12_COMPARISON_FUNC_NEVER, {0, 0, 0, 0}, 0, 0};
    if (device->lpVtbl->CreateCommittedResource(device, &local, D3D12_HEAP_FLAG_NONE, &tex,
            D3D12_RESOURCE_STATE_COPY_DEST, nullptr, resource_id, &sample_out) ||
        device->lpVtbl->CreateCommittedResource(device, &upload, D3D12_HEAP_FLAG_NONE, &bytes,
            D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, resource_id, &staging_out)) return 60;
    const auto staging = static_cast<ID3D12Resource*>(staging_out);
    if (staging->lpVtbl->Map(staging, 0, nullptr, &mapping)) return 61;
#ifdef RIKO_D3D12_BCPACK
    for (unsigned y = 0; y < sample_height; ++y)
        for (unsigned x = 0; x < sample_width; ++x)
            static_cast<volatile unsigned*>(mapping)[y * 64 + x] = decoded_bc1[y * sample_width + x];
#else
    static_cast<volatile unsigned*>(mapping)[0] = 0xffff0000; // blue
    static_cast<volatile unsigned*>(mapping)[1] = 0xff00ffff; // yellow
#endif
    staging->lpVtbl->Unmap(staging, 0, nullptr);
    if (device->lpVtbl->CreateDescriptorHeap(device, &srv, heap_id, reinterpret_cast<void**>(&sample_heaps[0])) ||
        device->lpVtbl->CreateDescriptorHeap(device, &sampler, heap_id, reinterpret_cast<void**>(&sample_heaps[1]))) return 62;
    auto srv_heap = sample_heaps[0];
    auto sampler_heap = sample_heaps[1];
    srv_heap->lpVtbl->GetCPUDescriptorHandleForHeapStart(srv_heap, &srv_cpu);
    sampler_heap->lpVtbl->GetCPUDescriptorHandleForHeapStart(sampler_heap, &sampler_cpu);
    srv_heap->lpVtbl->GetGPUDescriptorHandleForHeapStart(srv_heap, &srv_gpu);
    sampler_heap->lpVtbl->GetGPUDescriptorHandleForHeapStart(sampler_heap, &sampler_gpu);
    sample_image.pResource = static_cast<ID3D12Resource*>(sample_out);
    sample_image.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
    device->lpVtbl->CreateShaderResourceView(device, sample_image.pResource, nullptr, srv_cpu);
    device->lpVtbl->CreateSampler(device, &point, sampler_cpu);
    sample_bytes.pResource = staging;
    sample_bytes.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
    sample_bytes.PlacedFootprint.Footprint = {DXGI_FORMAT_R8G8B8A8_UNORM, sample_width, sample_height, 1, 256};
    sample_barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
    sample_barrier.Transition.pResource = sample_image.pResource;
    sample_barrier.Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
    sample_barrier.Transition.StateBefore = D3D12_RESOURCE_STATE_COPY_DEST;
    sample_barrier.Transition.StateAfter = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
    return 0;
}
#endif

static unsigned setup_draw(ID3D12Device* device) {
#ifdef RIKO_D3D12_SAMPLED
    if (const auto error = setup_sample(device)) return error;
#endif
    if (device->lpVtbl->CreateFence(device, 0, D3D12_FENCE_FLAG_NONE, fence_id, &fence_out)) return 45;
    fence_event = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    if (!fence_event) return 46;
    const auto manual = CreateEventW(nullptr, TRUE, TRUE, nullptr);
    if (!manual || WaitForSingleObject(manual, 0) != WAIT_OBJECT_0 ||
        WaitForSingleObject(manual, 0) != WAIT_OBJECT_0 || !ResetEvent(manual) ||
        WaitForSingleObject(manual, 1) != WAIT_TIMEOUT || !CloseHandle(manual) ||
        WaitForSingleObject(manual, 0) != WAIT_FAILED) return 47;
    if (device->lpVtbl->CreateRootSignature(device, 0, draw_root, sizeof(draw_root), root_id, &root_out)) return 40;
    pipeline_desc.pRootSignature = static_cast<ID3D12RootSignature*>(root_out);
    pipeline_desc.VS = {draw_vs, sizeof(draw_vs)};
    pipeline_desc.PS = {draw_ps, sizeof(draw_ps)};
    pipeline_desc.BlendState.RenderTarget[0].RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
    pipeline_desc.SampleMask = 0xffffffff;
    pipeline_desc.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
    pipeline_desc.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
    pipeline_desc.RasterizerState.DepthClipEnable = TRUE;
    pipeline_desc.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
    pipeline_desc.NumRenderTargets = 1;
    pipeline_desc.RTVFormats[0] = DXGI_FORMAT_R8G8B8A8_UNORM;
    pipeline_desc.SampleDesc.Count = 1;
    pipeline_desc.BlendState.RenderTarget[0].BlendEnable = TRUE;
    if (device->lpVtbl->CreateGraphicsPipelineState(device, &pipeline_desc, pipeline_id, &pipeline_out)
            != E_NOTIMPL || pipeline_out) return 44;
    pipeline_desc.BlendState.RenderTarget[0].BlendEnable = FALSE;
    if (device->lpVtbl->CreateGraphicsPipelineState(device, &pipeline_desc, pipeline_id, &pipeline_out)) return 41;
    if (device->lpVtbl->CreateCommittedResource(device, &readback, D3D12_HEAP_FLAG_NONE, &pixels,
            D3D12_RESOURCE_STATE_COPY_DEST, nullptr, resource_id, &pixels_out)) return 42;
    target_buffer.pResource = static_cast<ID3D12Resource*>(pixels_out);
    target_buffer.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
    target_buffer.PlacedFootprint.Footprint = {DXGI_FORMAT_R8G8B8A8_UNORM, 320, 180, 1, 1280};
    return 0;
}

static void record_draw(ID3D12GraphicsCommandList* list, ID3D12Resource* texture, unsigned frame) {
#ifdef RIKO_D3D12_SAMPLED
    if (!frame) {
        list->lpVtbl->CopyTextureRegion(list, &sample_image, 0, 0, 0, &sample_bytes, nullptr);
        list->lpVtbl->ResourceBarrier(list, 1, &sample_barrier);
    }
    list->lpVtbl->SetDescriptorHeaps(list, 2, sample_heaps);
#endif
    list->lpVtbl->ClearRenderTargetView(list, handle, background, 0, nullptr);
    list->lpVtbl->SetGraphicsRootSignature(list, static_cast<ID3D12RootSignature*>(root_out));
    list->lpVtbl->SetPipelineState(list, static_cast<ID3D12PipelineState*>(pipeline_out));
#ifdef RIKO_D3D12_SAMPLED
    list->lpVtbl->SetGraphicsRootDescriptorTable(list, 1, srv_gpu);
    list->lpVtbl->SetGraphicsRootDescriptorTable(list, 2, sampler_gpu);
#endif
    list->lpVtbl->SetGraphicsRoot32BitConstants(list, 0, 16, scene, 0);
    list->lpVtbl->SetGraphicsRoot32BitConstants(list, 0, 4, paint[frame], 12);
    list->lpVtbl->RSSetViewports(list, 1, &viewport);
    list->lpVtbl->RSSetScissorRects(list, 1, &scissor);
    list->lpVtbl->IASetPrimitiveTopology(list, D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    list->lpVtbl->OMSetRenderTargets(list, 1, &handle, FALSE, nullptr);
    list->lpVtbl->DrawInstanced(list, 3, 1, 0, 0);
    barrier.Transition.StateBefore = D3D12_RESOURCE_STATE_RENDER_TARGET;
    barrier.Transition.StateAfter = D3D12_RESOURCE_STATE_COPY_SOURCE;
    list->lpVtbl->ResourceBarrier(list, 1, &barrier);
    source_image.pResource = texture;
    source_image.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
    list->lpVtbl->CopyTextureRegion(list, &target_buffer, 0, 0, 0, &source_image, nullptr);
    barrier.Transition.StateBefore = D3D12_RESOURCE_STATE_COPY_SOURCE;
}

static bool check_pixels(unsigned frame) {
    auto buffer = static_cast<ID3D12Resource*>(pixels_out);
    if (buffer->lpVtbl->Map(buffer, 0, nullptr, &mapping)) return false;
    auto data = static_cast<volatile unsigned*>(mapping);
#if defined(RIKO_D3D12_BCPACK)
    const auto color = frame ? 0xff005300u : 0xff000052u;
#elif defined(RIKO_D3D12_SAMPLED)
    const auto color = frame ? 0xff00ff00u : 0xff0000ffu;
#else
    const auto color = frame ? 0xff00ff00u : 0xffff00ffu;
#endif
    bool matches = data[0] == 0xff000000u && data[90 * 320 + 160] == color &&
        data[150 * 320 + 160] == color && data[25 * 320 + 80] == 0xff000000u;
    unsigned covered = 0;
    for (unsigned index = 0; index < 320 * 180; ++index) {
        const auto pixel = data[index];
        covered += pixel == color;
        matches &= pixel == color || pixel == 0xff000000u;
    }
    buffer->lpVtbl->Unmap(buffer, 0, nullptr);
    return matches && covered >= 16080 && covered <= 16320;
}
#endif

extern "C" unsigned riko_entry() {
    if (CreateDXGIFactory2(0, *reference_factory, &factory_out)) return 10;
    auto factory = static_cast<IDXGIFactory2*>(factory_out);
    if (D3D12CreateDevice(nullptr, D3D_FEATURE_LEVEL_11_0, device_id, &device_out)) return 11;
    auto device = static_cast<ID3D12Device*>(device_out);
    if (device->lpVtbl->CreateCommandQueue(device, &direct, queue_id, &queue_out)) return 12;
    auto queue = static_cast<ID3D12CommandQueue*>(queue_out);
    HWND window = CreateWindowExW(0, L"STATIC", nullptr, WS_VISIBLE | WS_CAPTION | WS_SYSMENU,
                                  CW_USEDEFAULT, CW_USEDEFAULT, 320, 180, nullptr, nullptr, nullptr, nullptr);
    if (!window) return 13;
    if (factory->lpVtbl->CreateSwapChainForHwnd(factory, reinterpret_cast<IUnknown*>(queue), window,
                                              &desc, nullptr, nullptr, &base_chain)) return 14;
    if (base_chain->lpVtbl->QueryInterface(base_chain, chain_id, &chain_out)) return 15;
    base_chain->lpVtbl->Release(base_chain);
    auto chain = static_cast<IDXGISwapChain3*>(chain_out);
    if (chain->lpVtbl->GetDesc1(chain, &actual) || actual.BufferCount != 2 || actual.Height != 180 ||
        chain->lpVtbl->GetHwnd(chain, &actual_window) || actual_window != window) return 16;
    if (chain->lpVtbl->Present(chain, 1, 0) != DXGI_ERROR_INVALID_CALL) return 17;
    if (device->lpVtbl->CreateDescriptorHeap(device, &rtv, heap_id, &heap_out)) return 18;
    auto heap = static_cast<ID3D12DescriptorHeap*>(heap_out);
    heap->lpVtbl->GetCPUDescriptorHandleForHeapStart(heap, &handle);
    unsigned increment = device->lpVtbl->GetDescriptorHandleIncrementSize(device, D3D12_DESCRIPTOR_HEAP_TYPE_RTV);
    if (!handle.ptr || !increment) return 19;
    if (device->lpVtbl->CreateCommandAllocator(device, D3D12_COMMAND_LIST_TYPE_DIRECT, allocator_id, &allocator_out))
        return 20;
    auto allocator = static_cast<ID3D12CommandAllocator*>(allocator_out);
    if (device->lpVtbl->CreateCommandList(device, 0, D3D12_COMMAND_LIST_TYPE_DIRECT, allocator, nullptr, list_id, &list_out))
        return 21;
#ifdef RIKO_D3D12_DRAW
    if (const auto error = setup_draw(device)) return error;
#endif
    auto list = static_cast<ID3D12GraphicsCommandList*>(list_out);
    commands[0] = reinterpret_cast<ID3D12CommandList*>(list);
    barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
    barrier.Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
    for (unsigned frame = 0; frame < 2; ++frame) {
        if (chain->lpVtbl->GetCurrentBackBufferIndex(chain) != frame ||
            chain->lpVtbl->GetBuffer(chain, frame, resource_id, &texture_out)) return 22;
        auto texture = static_cast<ID3D12Resource*>(texture_out);
        device->lpVtbl->CreateRenderTargetView(device, texture, nullptr, handle);
        barrier.Transition.pResource = texture;
        barrier.Transition.StateBefore = D3D12_RESOURCE_STATE_PRESENT;
        barrier.Transition.StateAfter = D3D12_RESOURCE_STATE_RENDER_TARGET;
        list->lpVtbl->ResourceBarrier(list, 1, &barrier);
#ifdef RIKO_D3D12_DRAW
        record_draw(list, texture, frame);
#else
        list->lpVtbl->ClearRenderTargetView(list, handle, colors[frame], 0, nullptr);
        barrier.Transition.StateBefore = D3D12_RESOURCE_STATE_RENDER_TARGET;
#endif
        barrier.Transition.StateAfter = D3D12_RESOURCE_STATE_PRESENT;
        list->lpVtbl->ResourceBarrier(list, 1, &barrier);
        if (list->lpVtbl->Close(list)) return 23;
        queue->lpVtbl->ExecuteCommandLists(queue, 1, commands);
#ifdef RIKO_D3D12_DRAW
        auto fence = static_cast<ID3D12Fence*>(fence_out);
        if (fence->lpVtbl->SetEventOnCompletion(fence, frame + 1, fence_event) ||
            WaitForSingleObject(fence_event, 0) != WAIT_TIMEOUT ||
            queue->lpVtbl->Signal(queue, fence, frame + 1) ||
            WaitForSingleObject(fence_event, 5000) != WAIT_OBJECT_0 ||
            WaitForSingleObject(fence_event, 0) != WAIT_TIMEOUT) return 48;
        if (device->lpVtbl->GetDeviceRemovedReason(device) || !check_pixels(frame)) return 43;
#endif
        if (device->lpVtbl->GetDeviceRemovedReason(device) || chain->lpVtbl->Present(chain, 1, 0)) return 24;
        if (chain->lpVtbl->GetLastPresentCount(chain, &count) || count != frame + 1) return 25;
        texture->lpVtbl->Release(texture);
        handle.ptr += increment;
        if (!frame && (allocator->lpVtbl->Reset(allocator) || list->lpVtbl->Reset(list, allocator, nullptr))) return 26;
    }
    if (chain->lpVtbl->GetCurrentBackBufferIndex(chain) != 0) return 27;
    if (DestroyWindow(window)) return 28;
    chain->lpVtbl->Release(chain);
    if (!DestroyWindow(window)) return 29;
    list->lpVtbl->Release(list);
    allocator->lpVtbl->Release(allocator);
    heap->lpVtbl->Release(heap);
#ifdef RIKO_D3D12_DRAW
    auto pixels_buffer = static_cast<ID3D12Resource*>(pixels_out);
    pixels_buffer->lpVtbl->Release(pixels_buffer);
#ifdef RIKO_D3D12_SAMPLED
    for (auto descriptor : sample_heaps) descriptor->lpVtbl->Release(descriptor);
    auto upload_buffer = static_cast<ID3D12Resource*>(staging_out);
    upload_buffer->lpVtbl->Release(upload_buffer);
    auto sampled_texture = static_cast<ID3D12Resource*>(sample_out);
    sampled_texture->lpVtbl->Release(sampled_texture);
#endif
    auto pipeline = static_cast<ID3D12PipelineState*>(pipeline_out);
    pipeline->lpVtbl->Release(pipeline);
    auto root = static_cast<ID3D12RootSignature*>(root_out);
    root->lpVtbl->Release(root);
    auto fence = static_cast<ID3D12Fence*>(fence_out);
    if (!CloseHandle(fence_event) || fence->lpVtbl->Release(fence)) return 49;
#endif
    queue->lpVtbl->Release(queue);
    device->lpVtbl->Release(device);
    factory->lpVtbl->Release(factory);
    return 0;
}
