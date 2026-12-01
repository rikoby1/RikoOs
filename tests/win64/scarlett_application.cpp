#define WIN32_LEAN_AND_MEAN
#define CINTERFACE
#define WIDL_EXPLICIT_AGGREGATE_RETURNS
#include <d3d12.h>
#include <stdint.h>

extern "C" HRESULT WINAPI D3D12XboxCreateDevice(void*, const void*, REFIID, void**);
extern "C" HRESULT WINAPI D3D12ConfigureVirtualMemoryX(void*);

static const GUID device_id{0x189819f1, 0x1db6, 0x4b57, {0xbe, 0x54, 0x18, 0x21, 0x33, 0x9b, 0x85, 0xf7}};
static const GUID root_id{0xc54a6b66, 0x72df, 0x4ee8, {0x8b, 0xe5, 0xa9, 0x46, 0xa1, 0x42, 0x92, 0x14}};
static const GUID blob_id{0x8ba5fb08, 0x5195, 0x40e2, {0xac, 0x58, 0x0d, 0x98, 0x9c, 0x3a, 0x01, 0x02}};
static const GUID* volatile anchored_device_id = &device_id;

static const D3D12_DESCRIPTOR_RANGE1 srv{
    D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 0, 0, D3D12_DESCRIPTOR_RANGE_FLAG_NONE, D3D12_DESCRIPTOR_RANGE_OFFSET_APPEND};
static const D3D12_DESCRIPTOR_RANGE1 sampler{
    D3D12_DESCRIPTOR_RANGE_TYPE_SAMPLER, 1, 0, 0, D3D12_DESCRIPTOR_RANGE_FLAG_NONE, D3D12_DESCRIPTOR_RANGE_OFFSET_APPEND};
static D3D12_ROOT_PARAMETER parameter_10;
static D3D12_ROOT_PARAMETER1 parameters_11[3];
static D3D12_VERSIONED_ROOT_SIGNATURE_DESC desc;
static ID3D12Device* device;
static ID3DBlob *blob, *error, *queried;
static ID3D12RootSignature* root;
static uint32_t parameters[8] = {0x00020004};
static uint64_t va_config[4] = {0, 0, 0x1234, 0x5678};

static int serialize_and_create(unsigned version) {
    blob = nullptr;
    error = reinterpret_cast<ID3DBlob*>(1);
    if (D3D12SerializeVersionedRootSignature(&desc, &blob, &error) || !blob || error) return 1;
    if (blob->lpVtbl->QueryInterface(blob, blob_id, reinterpret_cast<void**>(&queried)) ||
        queried != blob || queried->lpVtbl->Release(queried) != 1) return 2;
    void* data = blob->lpVtbl->GetBufferPointer(blob);
    const SIZE_T size = blob->lpVtbl->GetBufferSize(blob);
    const auto* words = static_cast<const uint32_t*>(data);
    if (!words || size < 48 || words[0] != 0x43425844 || words[11] != version) return 3;
    if (device->lpVtbl->CreateRootSignature(device, 0, data, size, root_id, reinterpret_cast<void**>(&root))
        || !root) return 4;
    if (blob->lpVtbl->Release(blob) || root->lpVtbl->Release(root)) return 5;
    return 0;
}

extern "C" unsigned riko_entry() {
    if (D3D12ConfigureVirtualMemoryX(va_config) != E_NOTIMPL || va_config[2] != 0x1234 || va_config[3] != 0x5678 ||
        D3D12ConfigureVirtualMemoryX(reinterpret_cast<void*>(1)) != E_INVALIDARG) return 6;
    auto** output = reinterpret_cast<void**>(&device);
    parameters[1] = 1;
    if (D3D12XboxCreateDevice(nullptr, parameters, *anchored_device_id, output) != E_NOTIMPL || device) return 7;
    parameters[1] = 0;
    if (D3D12XboxCreateDevice(nullptr, parameters, root_id, output) != E_NOINTERFACE || device) return 8;
    if (D3D12XboxCreateDevice(nullptr, parameters, *anchored_device_id, output) || !device ||
        device->lpVtbl->GetNodeCount(device) != 1) return 10;
    if (device->lpVtbl->CheckFeatureSupport(device, D3D12_FEATURE_D3D12_OPTIONS, nullptr, 0) != E_NOTIMPL) return 9;
    parameter_10.ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    parameter_10.Constants.Num32BitValues = 16;
    desc.Version = D3D_ROOT_SIGNATURE_VERSION_1_0;
    desc.Desc_1_0.NumParameters = 1;
    desc.Desc_1_0.pParameters = &parameter_10;
    if (const int result = serialize_and_create(1)) return 10 + result;
    parameters_11[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    parameters_11[0].Constants.Num32BitValues = 16;
    parameters_11[1].DescriptorTable.NumDescriptorRanges = 1;
    parameters_11[1].DescriptorTable.pDescriptorRanges = &srv;
    parameters_11[1].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    parameters_11[2].DescriptorTable.NumDescriptorRanges = 1;
    parameters_11[2].DescriptorTable.pDescriptorRanges = &sampler;
    parameters_11[2].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    desc.Version = D3D_ROOT_SIGNATURE_VERSION_1_1;
    desc.Desc_1_1.NumParameters = 3;
    desc.Desc_1_1.pParameters = parameters_11;
    if (const int result = serialize_and_create(2)) return 20 + result;

    blob = reinterpret_cast<ID3DBlob*>(1);
    error = nullptr;
    desc.Desc_1_1.Flags = static_cast<D3D12_ROOT_SIGNATURE_FLAGS>(0x03000000);
    if (D3D12SerializeVersionedRootSignature(&desc, &blob, &error) != E_NOTIMPL || blob || !error)
        return 30;
    const auto* message = static_cast<const char*>(error->lpVtbl->GetBufferPointer(error));
    const SIZE_T size = error->lpVtbl->GetBufferSize(error);
    if (!message || !size || !message[0] || message[size - 1] || error->lpVtbl->Release(error)) return 31;
    if (D3D12SerializeVersionedRootSignature(reinterpret_cast<const D3D12_VERSIONED_ROOT_SIGNATURE_DESC*>(1),
                                              &blob, nullptr) != E_INVALIDARG || blob) return 32;
    return device->lpVtbl->Release(device);
}
