#include "boot_window.hpp"
#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <limits>
#include <iterator>
#include <list>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#include <unordered_map>

static void check(VkResult result, const char* name) {
    if (result != VK_SUCCESS)
        throw std::runtime_error(std::string(name) + " returned " + std::to_string(result));
}
#define VK_TRY(call) check(call, #call)

struct Cleanup {
    std::vector<std::function<void()>> calls;
    ~Cleanup() {
        for (auto it = calls.rbegin(); it != calls.rend(); ++it) (*it)();
    }
};

struct Allocation {
    VkDeviceMemory handle{};
    VkDeviceSize bytes{};
    uint32_t heap{};
};

static constexpr VkDeviceSize remaining(VkDeviceSize limit, VkDeviceSize used) {
    return limit - std::min(limit, used);
}
static_assert(remaining(100, 80) == 20 && remaining(100, 101) == 0);

constexpr VkDeviceSize MiB = 1024 * 1024;
constexpr VkDeviceSize LaptopVram = 4096 * MiB;
constexpr VkDeviceSize LaptopHeadroom = 256 * MiB;

struct ResidentBudgetExceeded : std::runtime_error {
    ResidentBudgetExceeded() : std::runtime_error("Device-local residency cap exceeded") {}
};

static bool supportsMesh(VkPhysicalDevice physical) {
    VkPhysicalDeviceMeshShaderFeaturesEXT mesh{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MESH_SHADER_FEATURES_EXT};
    VkPhysicalDeviceFeatures2 features{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2};
    features.pNext = &mesh;
    vkGetPhysicalDeviceFeatures2(physical, &features);
    VkPhysicalDeviceProperties properties{};
    vkGetPhysicalDeviceProperties(physical, &properties);
    return mesh.meshShader && properties.apiVersion >= VK_API_VERSION_1_2;
}

struct Gpu {
    VkPhysicalDevice physical;
    VkPhysicalDeviceProperties props{};
    VkPhysicalDeviceMemoryProperties memory{};
    mutable std::array<VkDeviceSize, VK_MAX_MEMORY_HEAPS> live{};
    mutable std::array<VkDeviceSize, VK_MAX_MEMORY_HEAPS> peak{};
    bool hasBudget{};
    VkDeviceSize localCap{};
    VkDeviceSize localReserve{};
    mutable VkDeviceSize localLive{};
    bool hasPipelineLibrary{};
    VkDevice device{};
    VkQueue queue{};
    VkCommandPool pool{};
    VkCommandBuffer cmd{};
    VkFence fence{};
    bool submissionPending{};
    Cleanup cleanup;

    explicit Gpu(VkPhysicalDevice physical, VkQueueFlags requiredQueue = VK_QUEUE_GRAPHICS_BIT,
                 bool mesh = false, bool library = false, VkDeviceSize testCap = 0,
                 VkSurfaceKHR surface = VK_NULL_HANDLE, bool dxilDescriptors = false)
        : physical(physical) {
        vkGetPhysicalDeviceProperties(physical, &props);
        vkGetPhysicalDeviceMemoryProperties(physical, &memory);
        VkDeviceSize largestLocal = 0;
        for (uint32_t heap = 0; heap < memory.memoryHeapCount; ++heap)
            if (deviceLocal(heap)) largestLocal = std::max(largestLocal, memory.memoryHeaps[heap].size);
        if (testCap) {
            localCap = testCap;
        } else if (props.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU &&
                   largestLocal > LaptopHeadroom && largestLocal <= LaptopVram) {
            localCap = largestLocal - LaptopHeadroom;
            localReserve = LaptopHeadroom;
        }
        uint32_t extensionCount = 0;
        VK_TRY(vkEnumerateDeviceExtensionProperties(physical, nullptr, &extensionCount, nullptr));
        std::vector<VkExtensionProperties> extensions(extensionCount);
        VK_TRY(vkEnumerateDeviceExtensionProperties(physical, nullptr, &extensionCount, extensions.data()));
        hasBudget = std::any_of(extensions.begin(), extensions.end(), [](const auto& item) {
            return std::strcmp(item.extensionName, VK_EXT_MEMORY_BUDGET_EXTENSION_NAME) == 0;
        });
        uint32_t count = 0;
        vkGetPhysicalDeviceQueueFamilyProperties(physical, &count, nullptr);
        std::vector<VkQueueFamilyProperties> families(count);
        vkGetPhysicalDeviceQueueFamilyProperties(physical, &count, families.data());
        uint32_t family = 0;
        for (; family < count; ++family) {
            if ((families[family].queueFlags & requiredQueue) != requiredQueue) continue;
            VkBool32 present = VK_TRUE;
            if (surface) VK_TRY(vkGetPhysicalDeviceSurfaceSupportKHR(physical, family, surface, &present));
            if (present) break;
        }
        if (family == count) throw std::runtime_error("No queue supports the verification workload");

        float priority = 1;
        VkDeviceQueueCreateInfo qi{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        qi.queueFamilyIndex = family;
        qi.queueCount = 1;
        qi.pQueuePriorities = &priority;
        VkDeviceCreateInfo di{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        di.queueCreateInfoCount = 1;
        di.pQueueCreateInfos = &qi;
        const char* meshExtension = VK_EXT_MESH_SHADER_EXTENSION_NAME;
        const char* swapchainExtension = VK_KHR_SWAPCHAIN_EXTENSION_NAME;
        if (surface) {
            di.enabledExtensionCount = 1;
            di.ppEnabledExtensionNames = &swapchainExtension;
        }
        VkPhysicalDeviceMeshShaderFeaturesEXT meshFeatures{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MESH_SHADER_FEATURES_EXT};
        if (mesh) {
            if (std::none_of(extensions.begin(), extensions.end(), [&](const auto& item) {
                return std::strcmp(item.extensionName, meshExtension) == 0;
            }))
                throw std::runtime_error("VK_EXT_mesh_shader is unavailable");
            meshFeatures.meshShader = VK_TRUE;
            di.enabledExtensionCount = 1;
            di.ppEnabledExtensionNames = &meshExtension;
            di.pNext = &meshFeatures;
        }
        const char* libraryExtensions[]{VK_EXT_GRAPHICS_PIPELINE_LIBRARY_EXTENSION_NAME,
                                         VK_KHR_PIPELINE_LIBRARY_EXTENSION_NAME};
        VkPhysicalDeviceGraphicsPipelineLibraryFeaturesEXT libraryFeatures{
            VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_GRAPHICS_PIPELINE_LIBRARY_FEATURES_EXT};
        if (library && std::all_of(std::begin(libraryExtensions), std::end(libraryExtensions), [&](const char* name) {
            return std::any_of(extensions.begin(), extensions.end(), [&](const auto& ext) {
                return std::strcmp(ext.extensionName, name) == 0;
            });
        })) {
            VkPhysicalDeviceFeatures2 available{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2};
            available.pNext = &libraryFeatures;
            vkGetPhysicalDeviceFeatures2(physical, &available);
            if (libraryFeatures.graphicsPipelineLibrary) {
                hasPipelineLibrary = true;
                di.pNext = &libraryFeatures;
                di.enabledExtensionCount = 2;
                di.ppEnabledExtensionNames = libraryExtensions;
            }
        }
        VkPhysicalDeviceVulkan12Features dxilFeatures{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES};
        VkPhysicalDeviceFeatures coreFeatures{};
        if (dxilDescriptors) {
            if (props.apiVersion < VK_API_VERSION_1_3)
                throw std::runtime_error("DXIL descriptor mode requires Vulkan 1.3 for SPIR-V 1.6");
            VkPhysicalDeviceVulkan12Features available12{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES};
            VkPhysicalDeviceFeatures2 available{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, &available12};
            vkGetPhysicalDeviceFeatures2(physical, &available);
            if (!available12.vulkanMemoryModel || !available.features.shaderSampledImageArrayDynamicIndexing)
                throw std::runtime_error("DXIL descriptor mode requires Vulkan memory model and sampled image array indexing");
            dxilFeatures.vulkanMemoryModel = VK_TRUE;
            coreFeatures.shaderSampledImageArrayDynamicIndexing = VK_TRUE;
            di.pNext = &dxilFeatures;
            di.pEnabledFeatures = &coreFeatures;
        }
        VK_TRY(vkCreateDevice(physical, &di, nullptr, &device));
        cleanup.calls.emplace_back([this]{ vkDestroyDevice(device, nullptr); });
        vkGetDeviceQueue(device, family, 0, &queue);
        VkCommandPoolCreateInfo pi{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        pi.queueFamilyIndex = family;
        pi.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
        VK_TRY(vkCreateCommandPool(device, &pi, nullptr, &pool));
        cleanup.calls.emplace_back([this]{ vkDestroyCommandPool(device, pool, nullptr); });
        VkCommandBufferAllocateInfo ai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        ai.commandPool = pool;
        ai.commandBufferCount = 1;
        ai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
        VK_TRY(vkAllocateCommandBuffers(device, &ai, &cmd));
        VkFenceCreateInfo fi{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        VK_TRY(vkCreateFence(device, &fi, nullptr, &fence));
        cleanup.calls.emplace_back([this]{ vkDestroyFence(device, fence, nullptr); });
    }

    uint32_t type(uint32_t bits, VkMemoryPropertyFlags required, VkMemoryPropertyFlags preferred = 0) const {
        uint32_t fallback = UINT32_MAX;
        for (uint32_t i = 0; i < memory.memoryTypeCount; ++i) {
            const auto flags = memory.memoryTypes[i].propertyFlags;
            if (!(bits & (1u << i)) || (flags & required) != required) continue;
            if ((flags & preferred) == preferred) return i;
            if (fallback == UINT32_MAX) fallback = i;
        }
        if (fallback != UINT32_MAX) return fallback;
        throw std::runtime_error("No suitable Vulkan memory type");
    }

    void submit(const std::function<void(VkCommandBuffer)>& record,
                const std::function<void()>& beforeWait = {}, VkSemaphore signal = VK_NULL_HANDLE) {
        if (submissionPending) throw std::logic_error("The Vulkan queue is already in use");
        VK_TRY(vkResetCommandBuffer(cmd, 0));
        VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        VK_TRY(vkBeginCommandBuffer(cmd, &bi));
        record(cmd);
        VK_TRY(vkEndCommandBuffer(cmd));
        VkSubmitInfo si{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        si.commandBufferCount = 1;
        si.pCommandBuffers = &cmd;
        si.signalSemaphoreCount = signal ? 1 : 0;
        si.pSignalSemaphores = signal ? &signal : nullptr;
        VK_TRY(vkResetFences(device, 1, &fence));
        VK_TRY(vkQueueSubmit(queue, 1, &si, fence));
        submissionPending = true;
        const auto wait = [&] {
            const auto result = vkWaitForFences(device, 1, &fence, VK_TRUE, UINT64_MAX);
            submissionPending = false;
            check(result, "vkWaitForFences");
        };
        if (beforeWait) {
            try {
                beforeWait();
            } catch (...) {
                wait();
                throw;
            }
        }
        wait();
    }

    bool deviceLocal(uint32_t heap) const {
        return (memory.memoryHeaps[heap].flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT) != 0;
    }

    void allocate(const VkMemoryAllocateInfo& info, Allocation& allocation) const {
        if (allocation.handle || info.memoryTypeIndex >= memory.memoryTypeCount)
            throw std::runtime_error("Invalid Vulkan allocation target");
        const uint32_t heap = memory.memoryTypes[info.memoryTypeIndex].heapIndex;
        const bool local = deviceLocal(heap);
        if (local && localCap && info.allocationSize > remaining(localCap, localLive))
            throw ResidentBudgetExceeded();
        if (info.allocationSize > remaining(memory.memoryHeaps[heap].size, live[heap]))
            throw std::runtime_error("Allocations exceed Vulkan heap capacity");
        if (hasBudget) {
            VkPhysicalDeviceMemoryBudgetPropertiesEXT budget{
                VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_BUDGET_PROPERTIES_EXT};
            VkPhysicalDeviceMemoryProperties2 properties{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_PROPERTIES_2};
            properties.pNext = &budget;
            vkGetPhysicalDeviceMemoryProperties2(physical, &properties);
            const auto available = remaining(budget.heapBudget[heap], budget.heapUsage[heap]);
            const auto reserve = local ? std::min(localReserve, memory.memoryHeaps[heap].size / 16) : 0;
            if (info.allocationSize > remaining(available, reserve))
                throw std::runtime_error("Allocation exceeds available Vulkan heap budget");
        }
        VkDeviceMemory handle{};
        VK_TRY(vkAllocateMemory(device, &info, nullptr, &handle));
        allocation = {handle, info.allocationSize, heap};
        live[heap] += info.allocationSize;
        if (local && localCap) localLive += info.allocationSize;
        peak[heap] = std::max(peak[heap], live[heap]);
    }

    void release(Allocation& allocation) const noexcept {
        if (!allocation.handle) return;
        vkFreeMemory(device, allocation.handle, nullptr);
        assert(live[allocation.heap] >= allocation.bytes);
        live[allocation.heap] -= allocation.bytes;
        if (deviceLocal(allocation.heap) && localCap) localLive -= allocation.bytes;
        allocation = {};
    }

    void reportMemory(uint32_t index) const {
        if (localLive) throw std::runtime_error("Device-local residency accounting did not return to zero");
        if (localCap)
            std::cout << "residency-policy\t" << index << '\t' << localCap << '\t' << localReserve << '\n';
        for (uint32_t heap = 0; heap < memory.memoryHeapCount; ++heap) {
            if (live[heap])
                throw std::runtime_error("Vulkan allocations outlived the verification scope");
            if (peak[heap])
                std::cout << "memory\t" << index << '\t' << heap << '\t' << live[heap]
                          << '\t' << peak[heap] << '\t' << memory.memoryHeaps[heap].size << '\n';
        }
    }
};

struct Buffer {
    VkDevice device;
    VkBuffer buffer{};
    Allocation allocation{};
    void* mapping{};
    VkDeviceSize size;
    bool coherent{};
    Cleanup cleanup;

    Buffer(const Gpu& gpu, VkDeviceSize bytes, VkMemoryPropertyFlags properties, VkMemoryPropertyFlags preferred = 0,
           VkBufferUsageFlags usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT)
        : device(gpu.device), size(bytes) {
        VkBufferCreateInfo bi{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        bi.size = bytes;
        bi.usage = usage;
        VK_TRY(vkCreateBuffer(device, &bi, nullptr, &buffer));
        cleanup.calls.emplace_back([this, owner = &gpu]{
            if (mapping) vkUnmapMemory(device, allocation.handle);
            vkDestroyBuffer(device, buffer, nullptr);
            owner->release(allocation);
        });
        VkMemoryRequirements mr{};
        vkGetBufferMemoryRequirements(device, buffer, &mr);
        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        ai.allocationSize = mr.size;
        ai.memoryTypeIndex = gpu.type(mr.memoryTypeBits, properties, preferred);
        coherent = gpu.memory.memoryTypes[ai.memoryTypeIndex].propertyFlags & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
        gpu.allocate(ai, allocation);
        VK_TRY(vkBindBufferMemory(device, buffer, allocation.handle, 0));
        if (properties & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT)
            VK_TRY(vkMapMemory(device, allocation.handle, 0, VK_WHOLE_SIZE, 0, &mapping));
    }

    void sync(bool flush) const {
        if (coherent) return;
        VkMappedMemoryRange range{VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE};
        range.memory = allocation.handle;
        range.size = VK_WHOLE_SIZE;
        if (flush) VK_TRY(vkFlushMappedMemoryRanges(device, 1, &range));
        else VK_TRY(vkInvalidateMappedMemoryRanges(device, 1, &range));
    }
};

static void verifyLocalBudget(Gpu& gpu, uint32_t index) {
    constexpr VkDeviceSize allocationSize = 2 * MiB;
    {
        Buffer live(gpu, allocationSize, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
        bool blocked = false;
        try {
            Buffer rejected(gpu, allocationSize, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
        } catch (const ResidentBudgetExceeded&) {
            blocked = true;
        }
        if (!blocked || gpu.localLive != live.allocation.bytes)
            throw std::runtime_error("Vulkan residency test did not reject the second allocation cleanly");
    }
    Buffer retry(gpu, allocationSize, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    if (gpu.localLive != retry.allocation.bytes)
        throw std::runtime_error("Vulkan residency test did not reclaim the released allocation");
    std::cout << "residency-budget\t" << index << '\t' << gpu.props.deviceName
              << '\t' << gpu.localCap << '\t' << retry.allocation.bytes << '\n';
}

static void barrier(VkCommandBuffer cmd, VkAccessFlags readAccess, VkPipelineStageFlags stage) {
    VkMemoryBarrier mb{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
    mb.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
    mb.dstAccessMask = readAccess;
    vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, stage, 0, 1, &mb, 0, nullptr, 0, nullptr);
}

static VkShaderModule shader(VkDevice device, const std::filesystem::path& path, Cleanup& cleanup) {
    std::ifstream f(path, std::ios::binary | std::ios::ate);
    auto len = f.tellg();
    if (len < 20 || len > 16 * 1024 * 1024 || static_cast<size_t>(len) % 4)
        throw std::runtime_error("Invalid shader size: " + path.string());
    std::vector<uint32_t> words(static_cast<size_t>(len) / 4);
    f.seekg(0);
    if (!f.read(reinterpret_cast<char*>(words.data()), len)) throw std::runtime_error("Incomplete shader");
    if (words[0] != 0x07230203 || words[3] == 0 || words[4] != 0)
        throw std::runtime_error("Invalid SPIR-V header: " + path.string());
    VkShaderModuleCreateInfo info{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
    info.codeSize = words.size() * 4;
    info.pCode = words.data();
    VkShaderModule module{};
    VK_TRY(vkCreateShaderModule(device, &info, nullptr, &module));
    cleanup.calls.emplace_back([=]{ vkDestroyShaderModule(device, module, nullptr); });
    return module;
}


// Shared by the synthetic compute oracle and the integrated indirect path.
class StorageCompute {
    VkPipeline pipeline_{};
    VkPipelineLayout layout_{};
    VkDescriptorSet descriptor_{};
    Cleanup cleanup;

public:
    StorageCompute(const Buffer& output, const std::filesystem::path& modulePath) {
        const auto device = output.device;
        VkDescriptorSetLayoutBinding binding{0, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, VK_SHADER_STAGE_COMPUTE_BIT};
        VkDescriptorSetLayoutCreateInfo layoutInfo{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        layoutInfo.bindingCount = 1;
        layoutInfo.pBindings = &binding;
        VkDescriptorSetLayout layout{};
        VK_TRY(vkCreateDescriptorSetLayout(device, &layoutInfo, nullptr, &layout));
        cleanup.calls.emplace_back([=]{ vkDestroyDescriptorSetLayout(device, layout, nullptr); });

        VkPipelineLayoutCreateInfo pipelineLayoutInfo{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        pipelineLayoutInfo.setLayoutCount = 1;
        pipelineLayoutInfo.pSetLayouts = &layout;
        VkPipelineLayout pipelineLayout{};
        VK_TRY(vkCreatePipelineLayout(device, &pipelineLayoutInfo, nullptr, &pipelineLayout));
        cleanup.calls.emplace_back([=]{ vkDestroyPipelineLayout(device, pipelineLayout, nullptr); });

        VkDescriptorPoolSize poolSize{VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1};
        VkDescriptorPoolCreateInfo poolInfo{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        poolInfo.maxSets = 1;
        poolInfo.poolSizeCount = 1;
        poolInfo.pPoolSizes = &poolSize;
        VkDescriptorPool pool{};
        VK_TRY(vkCreateDescriptorPool(device, &poolInfo, nullptr, &pool));
        cleanup.calls.emplace_back([=]{ vkDestroyDescriptorPool(device, pool, nullptr); });

        VkDescriptorSetAllocateInfo descriptorInfo{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        descriptorInfo.descriptorPool = pool;
        descriptorInfo.descriptorSetCount = 1;
        descriptorInfo.pSetLayouts = &layout;
        VkDescriptorSet descriptor{};
        VK_TRY(vkAllocateDescriptorSets(device, &descriptorInfo, &descriptor));
        VkDescriptorBufferInfo view{output.buffer, 0, output.size};
        VkWriteDescriptorSet write{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
        write.dstSet = descriptor;
        write.descriptorCount = 1;
        write.descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        write.pBufferInfo = &view;
        vkUpdateDescriptorSets(device, 1, &write, 0, nullptr);

        const auto module = shader(device, modulePath, cleanup);
        VkComputePipelineCreateInfo compute{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        compute.layout = pipelineLayout;
        compute.stage = {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO};
        compute.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
        compute.stage.module = module;
        compute.stage.pName = "main";
        VkPipeline pipeline{};
        VK_TRY(vkCreateComputePipelines(device, VK_NULL_HANDLE, 1, &compute, nullptr, &pipeline));
        cleanup.calls.emplace_back([=]{ vkDestroyPipeline(device, pipeline, nullptr); });
        pipeline_ = pipeline;
        layout_ = pipelineLayout;
        descriptor_ = descriptor;
    }

    void dispatch(VkCommandBuffer cmd, uint32_t workgroups) const {
        vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, pipeline_);
        vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, layout_, 0, 1, &descriptor_, 0, nullptr);
        vkCmdDispatch(cmd, workgroups, 1, 1);
    }
};


static void verifyWave64(Gpu& gpu, const std::filesystem::path& shaders, uint32_t deviceIndex, int sourceLane) {
    constexpr uint32_t groups = 4, rounds = 2, lanes = 64, fields = 5;
    VkPhysicalDeviceSubgroupProperties subgroup{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SUBGROUP_PROPERTIES};
    VkPhysicalDeviceProperties2 props{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2};
    props.pNext = &subgroup;
    vkGetPhysicalDeviceProperties2(gpu.physical, &props);
    if (!(subgroup.supportedStages & VK_SHADER_STAGE_COMPUTE_BIT) ||
        !(subgroup.supportedOperations & VK_SUBGROUP_FEATURE_BASIC_BIT))
        throw std::runtime_error("Compute subgroup operations are unavailable");

    Buffer output(gpu, sizeof(uint32_t) * groups * rounds * lanes * fields,
                  VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT, VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
                  VK_BUFFER_USAGE_STORAGE_BUFFER_BIT);
    StorageCompute compute(output, shaders / "wave64_probe.comp.spv");

    gpu.submit([&](VkCommandBuffer cmd) {
        compute.dispatch(cmd, groups);
        VkMemoryBarrier mb{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
        mb.srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT;
        mb.dstAccessMask = VK_ACCESS_HOST_READ_BIT;
        vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_HOST_BIT,
                             0, 1, &mb, 0, nullptr, 0, nullptr);
    });
    output.sync(false);

    const auto* actual = static_cast<const uint32_t*>(output.mapping);
    for (uint32_t group = 0; group < groups; ++group) {
        const std::array<uint64_t, groups> exec{UINT64_MAX, 0xffff00000000ffffull, 0x180000000ull, 0};
        for (uint32_t round = 0; round < rounds; ++round) {
            uint64_t ballot = exec[group];
            for (uint32_t lane = 0; lane < lanes; ++lane)
                if ((lane + round) % 3 == 1) ballot &= ~(uint64_t{1} << lane);
            uint32_t prefix = 0;
            for (uint32_t lane = 0; lane < lanes; ++lane, actual += fields) {
                const uint32_t expected[]{uint32_t(ballot), uint32_t(ballot >> 32), prefix,
                    group * 1000u + round * 100u + (sourceLane < 0 ? (lane ^ 32u) : uint32_t(sourceLane)),
                    subgroup.subgroupSize};
                if (!std::equal(std::begin(expected), std::end(expected), actual))
                    throw std::runtime_error("Wave64 compute result differs at group " + std::to_string(group) +
                                             ", round " + std::to_string(round) + ", lane " + std::to_string(lane));
                prefix += (ballot >> lane) & 1;
            }
        }
    }
    std::cout << "wave64\t" << deviceIndex << '\t' << gpu.props.deviceName << '\t' << subgroup.subgroupSize
              << '\t' << groups * rounds * lanes * fields << '\n';
}


struct Image {
    VkDevice device;
    VkImage image{};
    Allocation allocation{};
    VkImageView view{};
    VkExtent3D extent;
    static constexpr VkFormat format = VK_FORMAT_R8G8B8A8_UNORM;
    Cleanup cleanup;

    Image(const Gpu& gpu, VkExtent3D size, VkImageUsageFlags usage,
          const std::function<void(VkDeviceSize)>& admit = {}) : device(gpu.device), extent(size) {
        VkImageCreateInfo ii{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        ii.imageType = VK_IMAGE_TYPE_2D;
        ii.extent = size;
        ii.format = format;
        ii.mipLevels = ii.arrayLayers = 1;
        ii.samples = VK_SAMPLE_COUNT_1_BIT;
        ii.usage = usage;
        VK_TRY(vkCreateImage(device, &ii, nullptr, &image));
        cleanup.calls.emplace_back([this, owner = &gpu]{
            if (view) vkDestroyImageView(device, view, nullptr);
            vkDestroyImage(device, image, nullptr);
            owner->release(allocation);
        });
        VkMemoryRequirements mr{};
        vkGetImageMemoryRequirements(device, image, &mr);
        if (admit) admit(mr.size);
        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        ai.memoryTypeIndex = gpu.type(mr.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
        ai.allocationSize = mr.size;
        gpu.allocate(ai, allocation);
        VK_TRY(vkBindImageMemory(device, image, allocation.handle, 0));
        VkImageViewCreateInfo vi{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        vi.image = image;
        vi.viewType = VK_IMAGE_VIEW_TYPE_2D;
        vi.format = format;
        vi.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1};
        VK_TRY(vkCreateImageView(device, &vi, nullptr, &view));
    }
};

static void uploadTexture(Gpu& gpu, const Image& texture, const std::vector<uint8_t>& texels,
                          bool transferSource = false) {
    Buffer staging(gpu,texels.size(),VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT);
    std::memcpy(staging.mapping, texels.data(), texels.size());
    staging.sync(true);
    gpu.submit([&](VkCommandBuffer cmd) {
        VkImageMemoryBarrier layout{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
        layout.image = texture.image;
        layout.srcQueueFamilyIndex = layout.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        layout.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1};
        layout.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED;
        layout.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
        layout.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
        vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,
                             0,nullptr,0,nullptr,1,&layout);
        VkBufferImageCopy copy{};
        copy.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT,0,0,1};
        copy.imageExtent = texture.extent;
        vkCmdCopyBufferToImage(cmd,staging.buffer,texture.image,layout.newLayout,1,&copy);
        layout.oldLayout = layout.newLayout;
        layout.newLayout = transferSource ? VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL : VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        layout.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
        layout.dstAccessMask = transferSource ? VK_ACCESS_TRANSFER_READ_BIT : VK_ACCESS_SHADER_READ_BIT;
        vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_TRANSFER_BIT,
                             transferSource ? VK_PIPELINE_STAGE_TRANSFER_BIT : VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT,0,
                             0,nullptr,0,nullptr,1,&layout);
    });
}

class TextureCache {
    struct Entry {
        uint64_t key;
        std::shared_ptr<const Image> image;
    };

    Gpu& gpu;
    VkDeviceSize limit;
    VkDeviceSize resident = 0;
    // MRU at the back. The graphics probe uses a single queue and owns this
    // list on the recording thread. Descriptor sets keep strong read leases.
    std::list<Entry> entries;
    std::unordered_map<uint64_t, std::list<Entry>::iterator> lookup;

    void admit(VkDeviceSize bytes) {
        if (bytes > limit || (gpu.localCap && bytes > gpu.localCap))
            throw ResidentBudgetExceeded();
        auto required = bytes - std::min(bytes, remaining(limit, resident));
        if (gpu.localCap)
            required = std::max(required, bytes - std::min(bytes, remaining(gpu.localCap, gpu.localLive)));
        if (!required) {
            if (gpu.submissionPending) throw std::logic_error("Texture upload requires an idle recording queue");
            return;
        }
        VkDeviceSize available = 0;
        for (const auto& entry : entries)
            if (entry.image.use_count() == 1) available += entry.image->allocation.bytes;
        if (available < required) throw ResidentBudgetExceeded();
        if (gpu.submissionPending) throw std::logic_error("Texture upload requires an idle recording queue");
        for (auto it = entries.begin(); required;) {
            if (it->image.use_count() != 1) {
                ++it;
                continue;
            }
            const auto reclaimed = it->image->allocation.bytes;
            resident -= reclaimed;
            required = remaining(required, reclaimed);
            lookup.erase(it->key);
            it = entries.erase(it);
        }
    }

public:
    explicit TextureCache(Gpu& owner, VkDeviceSize bytes = 64 * MiB) : gpu(owner), limit(bytes) {}

    std::shared_ptr<const Image> get(uint64_t key, VkExtent3D extent, const std::vector<uint8_t>& pixels) {
        // Keys represent immutable uploads. A texture revision must use a new key.
        const auto found = lookup.find(key);
        if (found != lookup.end()) {
            const auto entry = found->second;
            if (entry->image->extent.width != extent.width || entry->image->extent.height != extent.height || extent.depth != 1)
                throw std::invalid_argument("Texture cache key reused with a different extent");
            entries.splice(entries.end(), entries, entry);
            return entry->image;
        }
        if (!extent.width || !extent.height || extent.depth != 1 ||
            extent.width > gpu.props.limits.maxImageDimension2D ||
            extent.height > gpu.props.limits.maxImageDimension2D ||
            pixels.size() % 4 || pixels.size() / 4 % extent.width || pixels.size() / 4 / extent.width != extent.height)
            throw std::invalid_argument("Invalid RGBA8 texture extent or byte count");
        auto image = std::make_shared<Image>(gpu, extent, VK_IMAGE_USAGE_SAMPLED_BIT |
            VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT,
            [&](VkDeviceSize bytes) { admit(bytes); });
        uploadTexture(gpu, *image, pixels);
        entries.push_back({key, image});
        try {
            lookup.emplace(key, std::prev(entries.end()));
        } catch (...) {
            entries.pop_back();
            throw;
        }
        resident += image->allocation.bytes;
        return image;
    }

    bool contains(uint64_t key) const {
        return lookup.find(key) != lookup.end();
    }

    void capAtCurrentResidency() {
        limit = resident;
    }
};

static void verifyTextureCache(Gpu& gpu, uint32_t index) {
    TextureCache cache(gpu);
    constexpr VkExtent3D extent{64,64,1};
    const std::vector<uint8_t> red(64 * 64 * 4, 0x35);
    const std::vector<uint8_t> blue(red.size(), 0xba);
    Buffer readback(gpu, red.size(), VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT);
    const auto readTexture = [&](const Image& image, const std::function<void()>& beforeWait = {}) {
        gpu.submit([&](VkCommandBuffer cmd) {
            VkImageMemoryBarrier layout{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
            layout.image = image.image;
            layout.srcQueueFamilyIndex = layout.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
            layout.oldLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
            layout.newLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
            layout.srcAccessMask = VK_ACCESS_SHADER_READ_BIT;
            layout.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
            layout.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
            vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                                 0, 0, nullptr, 0, nullptr, 1, &layout);
            VkBufferImageCopy copy{};
            copy.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
            copy.imageExtent = extent;
            vkCmdCopyImageToBuffer(cmd, image.image, layout.newLayout, readback.buffer, 1, &copy);
            std::swap(layout.oldLayout, layout.newLayout);
            std::swap(layout.srcAccessMask, layout.dstAccessMask);
            vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT,
                                 0, 0, nullptr, 0, nullptr, 1, &layout);
            barrier(cmd, VK_ACCESS_HOST_READ_BIT, VK_PIPELINE_STAGE_HOST_BIT);
        }, beforeWait);
        readback.sync(false);
    };
    {
        auto first = cache.get(1, extent, red);
        auto second = cache.get(2, extent, blue);
        cache.capAtCurrentResidency();
        if (cache.get(1, extent, red) != first)
            throw std::runtime_error("Texture cache hit changed the image");
        readTexture(*first, [&] {
            try {
                cache.get(3, extent, blue);
            } catch (const ResidentBudgetExceeded&) {
                return;
            }
            throw std::runtime_error("In-flight textures did not block eviction");
        });
    }
    if (std::memcmp(readback.mapping, red.data(), red.size()))
        throw std::runtime_error("Texture readback changed while GPU work held a lease");
    auto replacement = cache.get(3, extent, blue);
    if (!cache.contains(1) || cache.contains(2) || !cache.contains(3))
        throw std::runtime_error("Texture cache failed least-recently-used eviction after fence completion");
    readTexture(*replacement);
    if (std::memcmp(readback.mapping, blue.data(), blue.size()))
        throw std::runtime_error("Replacement texture differs after LRU eviction");
    std::cout << "texture-cache\t" << index << '\t' << gpu.props.deviceName
              << '\t' << red.size() << '\t' << replacement->allocation.bytes << '\n';
}

struct TextureSet {
    std::array<VkDescriptorSetLayout, 3> layouts{};
    std::array<VkDescriptorSet, 3> sets{};
    std::array<std::shared_ptr<const Image>, 2> textures;
    Buffer geometry;
    Cleanup cleanup;

    TextureSet(Gpu& gpu, std::shared_ptr<const Image> texture, std::shared_ptr<const Image> negative, bool mesh)
        : textures{std::move(negative), std::move(texture)}, geometry(gpu, 64, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT, 0, VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT) {
        const auto device = gpu.device;
        const float inputs[16] = {-0.75f,-0.75f,0,0, 0.75f,-0.75f,0,0, -0.75f,0.75f,0,0, 1,1,1,1};
        std::memcpy(geometry.mapping, inputs, sizeof(inputs));
        geometry.sync(true);
        const VkShaderStageFlags geometryStage = mesh ? VK_SHADER_STAGE_MESH_BIT_EXT : VK_SHADER_STAGE_VERTEX_BIT;
        VkSamplerCreateInfo si{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
        si.minFilter = si.magFilter = VK_FILTER_NEAREST;
        VkSampler sampler{};
        VK_TRY(vkCreateSampler(device,&si,nullptr,&sampler));
        cleanup.calls.emplace_back([=]{ vkDestroySampler(device,sampler,nullptr); });
        const std::array<VkDescriptorSetLayoutBinding, 3> bindings{{
            {2, VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE, 2, VK_SHADER_STAGE_FRAGMENT_BIT, nullptr},
            {0, VK_DESCRIPTOR_TYPE_SAMPLER, 1, VK_SHADER_STAGE_FRAGMENT_BIT, nullptr},
            {0, VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 1, geometryStage | VK_SHADER_STAGE_FRAGMENT_BIT, nullptr},
        }};
        for (size_t i = 0; i < layouts.size(); ++i) {
            VkDescriptorSetLayoutCreateInfo li{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
            li.bindingCount = 1;
            li.pBindings = &bindings[i];
            VK_TRY(vkCreateDescriptorSetLayout(device,&li,nullptr,&layouts[i]));
            const auto layout = layouts[i];
            cleanup.calls.emplace_back([=]{ vkDestroyDescriptorSetLayout(device,layout,nullptr); });
        }
        const std::array<VkDescriptorPoolSize, 3> sizes{{
            {bindings[0].descriptorType, 2}, {bindings[1].descriptorType, 1}, {bindings[2].descriptorType, 1},
        }};
        VkDescriptorPoolCreateInfo pi{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        pi.maxSets = static_cast<uint32_t>(sets.size());
        pi.poolSizeCount = static_cast<uint32_t>(sizes.size());
        pi.pPoolSizes = sizes.data();
        VkDescriptorPool pool{};
        VK_TRY(vkCreateDescriptorPool(device,&pi,nullptr,&pool));
        cleanup.calls.emplace_back([=]{ vkDestroyDescriptorPool(device,pool,nullptr); });
        VkDescriptorSetAllocateInfo ai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        ai.descriptorPool = pool;
        ai.pSetLayouts = layouts.data();
        ai.descriptorSetCount = static_cast<uint32_t>(sets.size());
        VK_TRY(vkAllocateDescriptorSets(device,&ai,sets.data()));
        const std::array<VkDescriptorImageInfo, 3> descriptors{{
            {VK_NULL_HANDLE, textures[0]->view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL},
            {VK_NULL_HANDLE, textures[1]->view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL},
            {sampler, VK_NULL_HANDLE, VK_IMAGE_LAYOUT_UNDEFINED},
        }};
        const VkDescriptorBufferInfo uniform{geometry.buffer, 0, geometry.size};
        std::array<VkWriteDescriptorSet, 3> writes{};
        for (size_t i = 0; i < writes.size(); ++i) {
            auto& write = writes[i];
            write.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            write.dstSet = sets[i];
            write.dstBinding = bindings[i].binding;
            write.descriptorType = bindings[i].descriptorType;
            write.descriptorCount = bindings[i].descriptorCount;
            if (i == 2) write.pBufferInfo = &uniform;
            else write.pImageInfo = &descriptors[i == 0 ? 0 : 2];
        }
        vkUpdateDescriptorSets(device,static_cast<uint32_t>(writes.size()),writes.data(),0,nullptr);
    }
};

// Render a known triangle. Its diagonal misses all sample centres in this viewport.
// Link four independently created libraries. Use the same layout and render
// pass for both shader-bearing parts and the final executable.
static VkPipeline buildGraphicsPipeline(const Gpu& gpu, const VkGraphicsPipelineCreateInfo& complete,
                                        Cleanup& cleanup) {
    const auto create = [&](const VkGraphicsPipelineCreateInfo& info) {
        VkPipeline pipeline{};
        VK_TRY(vkCreateGraphicsPipelines(gpu.device, VK_NULL_HANDLE, 1, &info, nullptr, &pipeline));
        cleanup.calls.emplace_back([device = gpu.device, pipeline]{ vkDestroyPipeline(device, pipeline, nullptr); });
        return pipeline;
    };
    if (!gpu.hasPipelineLibrary) return create(complete);

    VkGraphicsPipelineLibraryCreateInfoEXT library{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_LIBRARY_CREATE_INFO_EXT};
    const auto part = [&](VkGraphicsPipelineLibraryFlagsEXT subset) {
        library.flags = subset;
        VkGraphicsPipelineCreateInfo info{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
        info.pNext = &library;
        info.flags = VK_PIPELINE_CREATE_LIBRARY_BIT_KHR;
        return info;
    };
    auto input = part(VK_GRAPHICS_PIPELINE_LIBRARY_VERTEX_INPUT_INTERFACE_BIT_EXT);
    input.pVertexInputState = complete.pVertexInputState;
    input.pInputAssemblyState = complete.pInputAssemblyState;
    const auto inputLibrary = create(input);

    auto preraster = part(VK_GRAPHICS_PIPELINE_LIBRARY_PRE_RASTERIZATION_SHADERS_BIT_EXT);
    preraster.layout = complete.layout;
    preraster.renderPass = complete.renderPass;
    preraster.stageCount = 1;
    preraster.pStages = complete.pStages;
    preraster.pViewportState = complete.pViewportState;
    preraster.pRasterizationState = complete.pRasterizationState;
    const auto prerasterLibrary = create(preraster);

    auto fragment = part(VK_GRAPHICS_PIPELINE_LIBRARY_FRAGMENT_SHADER_BIT_EXT);
    fragment.layout = complete.layout;
    fragment.renderPass = complete.renderPass;
    fragment.stageCount = 1;
    fragment.pStages = complete.pStages + 1;
    fragment.pDepthStencilState = complete.pDepthStencilState;
    fragment.pMultisampleState = complete.pMultisampleState;
    const auto fragmentLibrary = create(fragment);

    auto output = part(VK_GRAPHICS_PIPELINE_LIBRARY_FRAGMENT_OUTPUT_INTERFACE_BIT_EXT);
    output.renderPass = complete.renderPass;
    output.pMultisampleState = complete.pMultisampleState;
    output.pColorBlendState = complete.pColorBlendState;
    const auto outputLibrary = create(output);

    const std::array parts{inputLibrary, prerasterLibrary, fragmentLibrary, outputLibrary};
    VkPipelineLibraryCreateInfoKHR link{VK_STRUCTURE_TYPE_PIPELINE_LIBRARY_CREATE_INFO_KHR};
    link.libraryCount = static_cast<uint32_t>(parts.size());
    link.pLibraries = parts.data();
    VkGraphicsPipelineCreateInfo executable{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
    executable.pNext = &link;
    executable.layout = complete.layout;
    executable.renderPass = complete.renderPass;
    return create(executable);
}

static std::vector<VkDrawIndirectCommand> readIndirectDraws(const std::filesystem::path& path) {
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error("Missing indirect draw packet");
    std::vector<VkDrawIndirectCommand> commands;
    static_assert(sizeof(VkDrawIndirectCommand) == 16);
    std::array<uint8_t, sizeof(VkDrawIndirectCommand)> bytes{};
    while (file.read(reinterpret_cast<char*>(bytes.data()), bytes.size())) {
        if (commands.size() == 2) throw std::runtime_error("At most two indirect draw packets are supported");
        const auto word = [&](size_t at) {
            return uint32_t(bytes[at]) | uint32_t(bytes[at + 1]) << 8 |
                   uint32_t(bytes[at + 2]) << 16 | uint32_t(bytes[at + 3]) << 24;
        };
        const VkDrawIndirectCommand command{word(0), word(4), word(8), word(12)};
        // Each fixture draw has a three-entry geometry descriptor.
        if ((command.vertexCount != 0 && command.vertexCount != 3) || command.instanceCount != 1 ||
            command.firstVertex || command.firstInstance)
            throw std::runtime_error("Indirect draw exceeds the reference geometry");
        commands.push_back(command);
    }
    if (file.bad() || !file.eof() || file.gcount() != 0 || commands.empty())
        throw std::runtime_error("Incomplete indirect draw packet stream");
    return commands;
}

struct IndexStream {
    size_t width;
    std::vector<uint8_t> bytes;

    size_t size() const { return bytes.size() / width; }
    uint32_t at(size_t index) const {
        const auto* word = bytes.data() + index * width;
        uint32_t value = uint32_t(word[0]) | uint32_t(word[1]) << 8;
        if (width == 4) value |= uint32_t(word[2]) << 16 | uint32_t(word[3]) << 24;
        return value;
    }
};

static IndexStream readTriangleIndices(const std::filesystem::path& path) {
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error("Missing index buffer");
    const auto width = file.get();
    if (width != 2 && width != 4) throw std::runtime_error("Unsupported index element width");
    IndexStream indices{static_cast<size_t>(width), {}};
    std::array<uint8_t, 4> bytes{};
    while (file.read(reinterpret_cast<char*>(bytes.data()), width)) {
        if (indices.size() == 64) throw std::runtime_error("Index buffer exceeds fixture limit");
        indices.bytes.insert(indices.bytes.end(), bytes.begin(), bytes.begin() + width);
    }
    if (file.bad() || !file.eof() || file.gcount() || indices.bytes.empty())
        throw std::runtime_error("Incomplete index buffer");
    return indices;
}

static std::vector<VkDrawIndexedIndirectCommand> readIndexedDraws(
        const std::filesystem::path& path, const IndexStream& indices) {
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error("Missing indexed indirect packet");
    std::vector<VkDrawIndexedIndirectCommand> commands;
    static_assert(sizeof(VkDrawIndexedIndirectCommand) == 20);
    std::array<uint8_t, 20> bytes{};
    while (file.read(reinterpret_cast<char*>(bytes.data()), bytes.size())) {
        if (commands.size() == 2) throw std::runtime_error("At most two indexed indirect packets are supported");
        const auto word = [&](size_t at) {
            return uint32_t(bytes[at]) | uint32_t(bytes[at+1]) << 8 |
                   uint32_t(bytes[at+2]) << 16 | uint32_t(bytes[at+3]) << 24;
        };
        const auto rawBase = word(12);
        const auto baseVertex = int32_t(int64_t(rawBase) - ((rawBase & 0x80000000u) ? (int64_t{1} << 32) : 0));
        const VkDrawIndexedIndirectCommand command{word(0), word(4), word(8), baseVertex, word(16)};
        if ((command.indexCount != 0 && command.indexCount != 3) || command.instanceCount != 1 ||
            command.firstInstance != 0 || command.firstIndex > indices.size() ||
            command.indexCount > indices.size() - command.firstIndex)
            throw std::runtime_error("Indexed indirect draw exceeds the bound index range");
        for (uint32_t i = 0; i < command.indexCount; ++i) {
            const auto vertex = int64_t(indices.at(command.firstIndex + i)) + command.vertexOffset;
            if (vertex < 0 || vertex >= 3)
                throw std::runtime_error("Indexed indirect draw exceeds the reference vertices");
        }
        commands.push_back(command);
    }
    if (file.bad() || !file.eof() || file.gcount() || commands.empty())
        throw std::runtime_error("Incomplete indexed indirect packet stream");
    return commands;
}

constexpr uint32_t referenceWidth = 128, referenceHeight = 96;
constexpr VkExtent2D bootWindowSize{384, 288};

class BootSwapchain {
    Gpu& gpu;
    VkExtent2D extent{};
    VkSwapchainKHR chain{};
    VkFence acquired{};
    std::vector<VkImage> images;
    std::vector<VkSemaphore> ready;
    Cleanup cleanup;

public:
    BootSwapchain(Gpu& gpu, VkSurfaceKHR surface) : gpu(gpu) {
        const auto device = gpu.device;
        VkSurfaceCapabilitiesKHR caps{};
        VK_TRY(vkGetPhysicalDeviceSurfaceCapabilitiesKHR(gpu.physical, surface, &caps));
        if (!(caps.supportedUsageFlags & VK_IMAGE_USAGE_TRANSFER_DST_BIT) ||
            !(caps.supportedCompositeAlpha & VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR))
            throw std::runtime_error("Vulkan surface requires transfer destination and opaque alpha support");
        extent = caps.currentExtent;
        if (extent.width == UINT32_MAX)
            extent = {std::clamp(bootWindowSize.width, caps.minImageExtent.width, caps.maxImageExtent.width),
                      std::clamp(bootWindowSize.height, caps.minImageExtent.height, caps.maxImageExtent.height)};
        if (!extent.width || !extent.height || extent.width > INT32_MAX || extent.height > INT32_MAX)
            throw std::runtime_error("Vulkan surface has no usable extent");
        uint32_t count{};
        VK_TRY(vkGetPhysicalDeviceSurfaceFormatsKHR(gpu.physical, surface, &count, nullptr));
        std::vector<VkSurfaceFormatKHR> formats(count);
        VK_TRY(vkGetPhysicalDeviceSurfaceFormatsKHR(gpu.physical, surface, &count, formats.data()));
        const auto format = std::find_if(formats.begin(), formats.end(), [&](const auto& item) {
            if (item.colorSpace != VK_COLOR_SPACE_SRGB_NONLINEAR_KHR ||
                (item.format != VK_FORMAT_R8G8B8A8_UNORM && item.format != VK_FORMAT_B8G8R8A8_UNORM))
                return false;
            VkFormatProperties props{};
            vkGetPhysicalDeviceFormatProperties(gpu.physical, item.format, &props);
            return (props.optimalTilingFeatures & VK_FORMAT_FEATURE_BLIT_DST_BIT) != 0;
        });
        VkFormatProperties source{};
        vkGetPhysicalDeviceFormatProperties(gpu.physical, VK_FORMAT_R8G8B8A8_UNORM, &source);
        if (format == formats.end() || !(source.optimalTilingFeatures & VK_FORMAT_FEATURE_BLIT_SRC_BIT))
            throw std::runtime_error("Vulkan surface has no compatible UNORM blit format");

        VkSwapchainCreateInfoKHR info{VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR};
        info.surface = surface;
        info.minImageCount = std::max(2u, caps.minImageCount);
        if (caps.maxImageCount) info.minImageCount = std::min(info.minImageCount, caps.maxImageCount);
        info.imageFormat = format->format;
        info.imageColorSpace = format->colorSpace;
        info.imageExtent = extent;
        info.imageArrayLayers = 1;
        info.imageUsage = VK_IMAGE_USAGE_TRANSFER_DST_BIT;
        info.imageSharingMode = VK_SHARING_MODE_EXCLUSIVE;
        info.preTransform = caps.currentTransform;
        info.compositeAlpha = VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR;
        info.presentMode = VK_PRESENT_MODE_FIFO_KHR;
        info.clipped = VK_TRUE;
        VK_TRY(vkCreateSwapchainKHR(device, &info, nullptr, &chain));
        cleanup.calls.emplace_back([=]{ vkDestroySwapchainKHR(device, chain, nullptr); });
        VK_TRY(vkGetSwapchainImagesKHR(device, chain, &count, nullptr));
        images.resize(count);
        ready.resize(count);
        VK_TRY(vkGetSwapchainImagesKHR(device, chain, &count, images.data()));
        VkSemaphoreCreateInfo semaphore{VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO};
        for (auto& handle : ready) {
            VK_TRY(vkCreateSemaphore(device, &semaphore, nullptr, &handle));
            cleanup.calls.emplace_back([device, handle]{ vkDestroySemaphore(device, handle, nullptr); });
        }
        VkFenceCreateInfo fence{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        VK_TRY(vkCreateFence(device, &fence, nullptr, &acquired));
        cleanup.calls.emplace_back([=]{ vkDestroyFence(device, acquired, nullptr); });
    }

    ~BootSwapchain() { vkQueueWaitIdle(gpu.queue); }

    void present(const Image& source) {
        uint32_t index{};
        constexpr uint64_t timeout = 5'000'000'000;
        VK_TRY(vkResetFences(gpu.device, 1, &acquired));
        auto result = vkAcquireNextImageKHR(gpu.device, chain, timeout, VK_NULL_HANDLE, acquired, &index);
        if (result != VK_SUBOPTIMAL_KHR) check(result, "vkAcquireNextImageKHR");
        // Once acquired, keep the fence alive until its signal has been consumed.
        VK_TRY(vkWaitForFences(gpu.device, 1, &acquired, VK_TRUE, UINT64_MAX));
        gpu.submit([&](VkCommandBuffer cmd) {
            VkImageMemoryBarrier layout{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
            layout.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED; // A full blit overwrites each acquired image.
            layout.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
            layout.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
            layout.srcQueueFamilyIndex = layout.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
            layout.image = images.at(index);
            layout.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
            vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                                 0, 0, nullptr, 0, nullptr, 1, &layout);
            VkImageBlit region{};
            region.srcSubresource = region.dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
            region.srcOffsets[1] = {int32_t(source.extent.width), int32_t(source.extent.height), 1};
            region.dstOffsets[1] = {int32_t(extent.width), int32_t(extent.height), 1};
            vkCmdBlitImage(cmd, source.image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                           layout.image, layout.newLayout, 1, &region, VK_FILTER_NEAREST);
            layout.oldLayout = layout.newLayout;
            layout.newLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;
            layout.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
            layout.dstAccessMask = 0;
            vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,
                                 0, 0, nullptr, 0, nullptr, 1, &layout);
        }, {}, ready.at(index));
        VkPresentInfoKHR info{VK_STRUCTURE_TYPE_PRESENT_INFO_KHR};
        info.waitSemaphoreCount = info.swapchainCount = 1;
        info.pWaitSemaphores = &ready[index];
        info.pSwapchains = &chain;
        info.pImageIndices = &index;
        result = vkQueuePresentKHR(gpu.queue, &info);
        if (result != VK_SUBOPTIMAL_KHR) check(result, "vkQueuePresentKHR");
    }
};

static void presentApplicationImage(Gpu& gpu, BootSwapchain& swapchain, const std::filesystem::path& path) {
    std::ifstream file(path, std::ios::binary);
    uint32_t width{}, height{};
    if (!file.read(reinterpret_cast<char*>(&width), sizeof(width)) ||
        !file.read(reinterpret_cast<char*>(&height), sizeof(height)) ||
        !width || !height || width > 2048 || height > 2048)
        throw std::runtime_error("Invalid application RGBA extent");
    std::vector<uint8_t> pixels(size_t(width) * height * 4);
    if (!file.read(reinterpret_cast<char*>(pixels.data()), pixels.size()) ||
        file.peek() != std::ifstream::traits_type::eof() || file.bad())
        throw std::runtime_error("Invalid application RGBA payload");
    Image source(gpu, {width, height, 1}, VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT |
                                         VK_IMAGE_USAGE_TRANSFER_SRC_BIT);
    uploadTexture(gpu, source, pixels, true);
    Buffer readback(gpu, pixels.size(), VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT);
    gpu.submit([&](VkCommandBuffer cmd) {
        VkBufferImageCopy region{};
        region.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
        region.imageExtent = source.extent;
        vkCmdCopyImageToBuffer(cmd, source.image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                               readback.buffer, 1, &region);
    });
    readback.sync(false);
    if (std::memcmp(readback.mapping, pixels.data(), pixels.size()))
        throw std::runtime_error("Application RGBA upload did not round-trip");
    swapchain.present(source);
    std::cout << "application_image\t" << width << '\t' << height << '\t' << pixels.size() << '\n';
}

static std::vector<uint8_t> readVideoFrame(const std::filesystem::path& path,
                                          uint32_t width = referenceWidth, uint32_t height = referenceHeight) {
    std::ifstream file(path, std::ios::binary);
    std::vector<uint8_t> bytes(width * height * 4);
    if (!file.read(reinterpret_cast<char*>(bytes.data()), bytes.size()) ||
        file.peek() != std::ifstream::traits_type::eof() || file.bad())
        throw std::runtime_error("Video frame must contain exactly one plane of the selected extent");
    return bytes;
}

static size_t raster(Gpu& gpu, const std::filesystem::path& shaders, const std::string& mode,
                     BootSwapchain* swapchain = nullptr, const std::string& frame = "video") {
    constexpr uint32_t w = referenceWidth, h = referenceHeight;
    const bool mesh = mode == "mesh", vertexParams = mode == "vertex-params" || mode == "vertex-library";
    const bool computeIndirect = mode == "indirect-compute";
    const bool indexed = mode == "indexed-indirect" || mode == "indexed-present";
    const bool video = mode == "video-frame" || mode == "video-present";
    VkDevice device = gpu.device;
    std::unique_ptr<Buffer> draws;
    std::unique_ptr<Buffer> indexBuffer;
    VkIndexType indexType = VK_INDEX_TYPE_UINT16;
    std::unique_ptr<StorageCompute> gate;
    VkDeviceSize drawStride = sizeof(VkDrawIndirectCommand);
    bool split = false;
    if (indexed) {
        const auto indices = readTriangleIndices(shaders / "indices.bin");
        indexType = indices.width == 4 ? VK_INDEX_TYPE_UINT32 : VK_INDEX_TYPE_UINT16;
        const auto commands = readIndexedDraws(shaders / "draw.bin", indices);
        split = commands.size() == 2;
        drawStride = sizeof(VkDrawIndexedIndirectCommand);
        const auto indexBytes = indices.bytes.size();
        const auto indexTransferBytes = (indexBytes + 3) & ~size_t{3};
        indexBuffer = std::make_unique<Buffer>(gpu, indexTransferBytes, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, 0,
                                               VK_BUFFER_USAGE_INDEX_BUFFER_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT);
        draws = std::make_unique<Buffer>(gpu, commands.size() * drawStride,
                                         VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, 0,
                                         VK_BUFFER_USAGE_INDIRECT_BUFFER_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT);
        Buffer staging(gpu, indexTransferBytes + draws->size, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT,
                       0, VK_BUFFER_USAGE_TRANSFER_SRC_BIT);
        auto* mapped = static_cast<uint8_t*>(staging.mapping);
        std::memcpy(mapped, indices.bytes.data(), indexBytes);
        std::memset(mapped + indexBytes, 0, indexTransferBytes - indexBytes);
        std::memcpy(mapped + indexTransferBytes, commands.data(), draws->size);
        staging.sync(true);
        gpu.submit([&](VkCommandBuffer cmd) {
            const VkBufferCopy uploadIndices{0, 0, indexTransferBytes};
            const VkBufferCopy uploadDraws{indexTransferBytes, 0, draws->size};
            vkCmdCopyBuffer(cmd, staging.buffer, indexBuffer->buffer, 1, &uploadIndices);
            vkCmdCopyBuffer(cmd, staging.buffer, draws->buffer, 1, &uploadDraws);
            barrier(cmd, VK_ACCESS_INDEX_READ_BIT | VK_ACCESS_INDIRECT_COMMAND_READ_BIT,
                    VK_PIPELINE_STAGE_VERTEX_INPUT_BIT | VK_PIPELINE_STAGE_DRAW_INDIRECT_BIT);
        });
    } else if (mode == "indirect" || computeIndirect) {
        const auto commands = readIndirectDraws(shaders / "draw.bin");
        split = commands.size() == 2;
        const auto size = commands.size() * sizeof(VkDrawIndirectCommand);
        VkBufferUsageFlags usage = VK_BUFFER_USAGE_INDIRECT_BUFFER_BIT;
        if (computeIndirect) usage |= VK_BUFFER_USAGE_STORAGE_BUFFER_BIT;
        draws = std::make_unique<Buffer>(gpu, size, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT, 0, usage);
        std::memcpy(draws->mapping, commands.data(), size);
        draws->sync(true);
        if (computeIndirect)
            gate = std::make_unique<StorageCompute>(*draws, shaders / "scene.indirect.comp.spv");
    }
    const auto expectedFrame = video ? readVideoFrame(shaders / (frame + ".expected")) : std::vector<uint8_t>{};
    Image target(gpu,{w,h,1},VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT);
    TextureCache cache(gpu);
    auto texture = video ? cache.get(0, {w,h,1}, readVideoFrame(shaders / (frame + ".y")))
                         : cache.get(0, {2,2,1}, indexed ? readVideoFrame(shaders / "material.0.rgba", 2, 2)
                             : std::vector<uint8_t>{0,255,0,255, 255,255,0,255, 255,255,0,255, 0,255,0,255});
    std::shared_ptr<const Image> alternate;
    if (video) {
        const auto uv = shaders / (frame + ".uv");
        const auto length = std::filesystem::file_size(uv);
        if (length != w * h && length != w * h * 4)
            throw std::runtime_error("Video frame must contain exactly one 4:2:0 or 4:4:4 chroma plane");
        const uint32_t step = length == w * h ? 2 : 1;
        alternate = cache.get(1, {w/step,h/step,1}, readVideoFrame(uv, w/step, h/step));
    } else {
        alternate = cache.get(1, {2,2,1}, {255,0,255,255, 255,0,255,255, 255,0,255,255, 255,0,255,255});
    }
    TextureSet textureSet(gpu, std::move(texture), alternate, mesh);
    std::unique_ptr<TextureSet> secondary;
    if (split) {
        auto material = cache.get(2, {2,2,1}, indexed ? readVideoFrame(shaders / "material.1.rgba", 2, 2)
            : std::vector<uint8_t>{0,0,128,255, 0,255,128,255, 0,255,128,255, 0,0,128,255});
        secondary = std::make_unique<TextureSet>(gpu, std::move(material), std::move(alternate), false);
    }
    Cleanup cleanup;

    VkAttachmentDescription attachment{};
    attachment.format = target.format;
    attachment.samples = VK_SAMPLE_COUNT_1_BIT;
    attachment.loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR;
    attachment.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    attachment.stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
    attachment.stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
    attachment.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    attachment.finalLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
    VkAttachmentReference color{0,VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
    VkSubpassDescription subpass{};
    subpass.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS;
    subpass.colorAttachmentCount = 1;
    subpass.pColorAttachments = &color;
    VkSubpassDependency dep{};
    dep.srcSubpass = 0;
    dep.dstSubpass = VK_SUBPASS_EXTERNAL;
    dep.srcStageMask = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT;
    dep.dstStageMask = VK_PIPELINE_STAGE_TRANSFER_BIT;
    dep.srcAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT;
    dep.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
    VkRenderPassCreateInfo ri{VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO};
    ri.attachmentCount = ri.subpassCount = ri.dependencyCount = 1;
    ri.pAttachments = &attachment;
    ri.pSubpasses = &subpass;
    ri.pDependencies = &dep;
    VkRenderPass renderPass{};
    VK_TRY(vkCreateRenderPass(device, &ri, nullptr, &renderPass));
    cleanup.calls.emplace_back([=]{ vkDestroyRenderPass(device, renderPass, nullptr); });
    VkFramebufferCreateInfo fi{VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO};
    fi.renderPass = renderPass;
    fi.attachmentCount = fi.layers = 1;
    fi.pAttachments = &target.view;
    fi.width = w;
    fi.height = h;
    VkFramebuffer framebuffer{};
    VK_TRY(vkCreateFramebuffer(device, &fi, nullptr, &framebuffer));
    cleanup.calls.emplace_back([=]{ vkDestroyFramebuffer(device, framebuffer, nullptr); });

    VkPipelineShaderStageCreateInfo stages[2]{};
    for (auto& stage : stages) {
        stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
        stage.pName = "main";
    }
    stages[0].stage = mesh ? VK_SHADER_STAGE_MESH_BIT_EXT : VK_SHADER_STAGE_VERTEX_BIT;
    stages[0].module = shader(device, shaders / (mesh ? "scene.mesh.spv" : "scene.vert.spv"), cleanup);
    stages[1].stage = VK_SHADER_STAGE_FRAGMENT_BIT;
    stages[1].module = shader(device, shaders / "scene.frag.spv", cleanup);
    VkPipelineLayoutCreateInfo li{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
    li.setLayoutCount = static_cast<uint32_t>(textureSet.layouts.size());
    li.pSetLayouts = textureSet.layouts.data();
    const std::array<uint32_t, 4> shaderInput{2, 0, 0, 0};
    VkPushConstantRange shaderRange{VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof(shaderInput)};
    li.pushConstantRangeCount = 1;
    li.pPushConstantRanges = &shaderRange;
    VkPipelineLayout layout{};
    VK_TRY(vkCreatePipelineLayout(device, &li, nullptr, &layout));
    cleanup.calls.emplace_back([=]{ vkDestroyPipelineLayout(device, layout, nullptr); });
    VkPipelineVertexInputStateCreateInfo vertices{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
    VkPipelineInputAssemblyStateCreateInfo assembly{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
    assembly.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;
    const auto viewWidth = split ? w / 2 : w;
    VkViewport viewport{0,0,float(viewWidth),float(h),0,1};
    VkRect2D scissor{{0,0},{viewWidth,h}};
    VkPipelineViewportStateCreateInfo vp{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
    vp.scissorCount = vp.viewportCount = 1;
    vp.pViewports = &viewport;
    vp.pScissors = &scissor;
    VkPipelineRasterizationStateCreateInfo rs{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
    rs.polygonMode = VK_POLYGON_MODE_FILL;
    rs.lineWidth = 1;
    VkPipelineMultisampleStateCreateInfo ms{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
    ms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;
    VkPipelineColorBlendAttachmentState blend{};
    blend.colorWriteMask = 15;
    VkPipelineColorBlendStateCreateInfo bs{VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO};
    bs.attachmentCount = 1;
    bs.pAttachments = &blend;
    VkGraphicsPipelineCreateInfo pi{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
    pi.layout = layout;
    pi.renderPass = renderPass;
    pi.stageCount = 2;
    pi.pStages = stages;
    pi.pVertexInputState = mesh ? nullptr : &vertices;
    pi.pInputAssemblyState = mesh ? nullptr : &assembly;
    pi.pViewportState = &vp;
    pi.pRasterizationState = &rs;
    pi.pMultisampleState = &ms;
    pi.pColorBlendState = &bs;
    const auto pipeline = buildGraphicsPipeline(gpu, pi, cleanup);
    VkPipeline secondPipeline{};
    if (split) {
        viewport.x = float(viewWidth);
        scissor.offset.x = static_cast<int32_t>(viewWidth);
        stages[1].module = shader(device, shaders / "scene.second.frag.spv", cleanup);
        secondPipeline = buildGraphicsPipeline(gpu, pi, cleanup);
    }
    Buffer readback(gpu,w*h*4,VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT,VK_MEMORY_PROPERTY_HOST_CACHED_BIT);
    const auto drawMesh = mesh ? reinterpret_cast<PFN_vkCmdDrawMeshTasksEXT>(
        vkGetDeviceProcAddr(device, "vkCmdDrawMeshTasksEXT")) : nullptr;
    if (mesh && !drawMesh) throw std::runtime_error("Mesh draw entry point missing");
    gpu.submit([&](VkCommandBuffer cmd) {
        if (gate) {
            gate->dispatch(cmd, 1);
            VkBufferMemoryBarrier generated{VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER};
            generated.srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT;
            generated.dstAccessMask = VK_ACCESS_INDIRECT_COMMAND_READ_BIT;
            generated.srcQueueFamilyIndex = generated.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
            generated.buffer = draws->buffer;
            generated.size = draws->size;
            vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_DRAW_INDIRECT_BIT,
                                 0, 0, nullptr, 1, &generated, 0, nullptr);
        }
        VkClearValue clear{};
        clear.color.float32[2] = clear.color.float32[3] = 1;
        VkRenderPassBeginInfo begin{VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO};
        begin.renderPass = renderPass;
        begin.framebuffer = framebuffer;
        begin.renderArea = {{0,0},{w,h}};
        begin.clearValueCount = 1;
        begin.pClearValues = &clear;
        vkCmdBeginRenderPass(cmd, &begin, VK_SUBPASS_CONTENTS_INLINE);
        if (indexBuffer) vkCmdBindIndexBuffer(cmd, indexBuffer->buffer, 0, indexType);
        const auto recordDraw = [&](VkPipeline active, const TextureSet& sets, VkDeviceSize offset) {
            vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_GRAPHICS,active);
            vkCmdBindDescriptorSets(cmd,VK_PIPELINE_BIND_POINT_GRAPHICS,layout,0,
                                    static_cast<uint32_t>(sets.sets.size()),sets.sets.data(),0,nullptr);
            vkCmdPushConstants(cmd, layout, VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof(shaderInput), shaderInput.data());
            if (drawMesh) drawMesh(cmd, 1, 1, 1);
            else if (indexBuffer) vkCmdDrawIndexedIndirect(cmd, draws->buffer, offset, 1, static_cast<uint32_t>(drawStride));
            else if (draws) vkCmdDrawIndirect(cmd, draws->buffer, offset, 1, static_cast<uint32_t>(drawStride));
            else vkCmdDraw(cmd, 3, 1, 0, 0);
        };
        recordDraw(pipeline, textureSet, 0);
        if (secondPipeline) recordDraw(secondPipeline, *secondary, drawStride);
        vkCmdEndRenderPass(cmd);
        VkBufferImageCopy region{};
        region.imageExtent = target.extent;
        region.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT,0,0,1};
        vkCmdCopyImageToBuffer(cmd,target.image,attachment.finalLayout,readback.buffer,1,&region);
        barrier(cmd, VK_ACCESS_HOST_READ_BIT, VK_PIPELINE_STAGE_HOST_BIT);
    });
    readback.sync(false);
    const auto* pixels = static_cast<const uint8_t*>(readback.mapping);
    size_t mismatched = 0;
    if (video) {
        for (size_t i = 0; i < expectedFrame.size(); i += 4)
            mismatched += std::memcmp(expectedFrame.data() + i, pixels + i, 4) != 0;
        if (!mismatched && swapchain) swapchain->present(target);
        return mismatched;
    }
    const int width = static_cast<int>(viewWidth);
    const int span = width * 3 / 4;
    for (int y = 0; y < int(h); ++y) for (int x = 0; x < int(w); ++x) {
        const int localX = x % width;
        const bool inside = localX >= width / 8 && y >= 12 &&
                            (2*localX+1-width/4)*72 + (2*y+1-24)*span < 2*span*72;
        const uint8_t checker = ((x/8 + y/8) % 2) ? 255 : 0;
        std::array<uint8_t,4> expected{0, 0, 255, 255};
        if (inside)
            expected = split && x >= width ? std::array<uint8_t,4>{0, checker, 128, 255}
                                          : std::array<uint8_t,4>{checker, 255, 0, 255};
        if (vertexParams)
            expected = {uint8_t(x < int(w / 2) ? 255 : 0), uint8_t(y >= int(h / 2) ? 255 : 0), 255, 255};
        mismatched += std::memcmp(expected.data(), pixels+4*(w*y+x), 4) != 0;
    }
    if (!mismatched && swapchain) swapchain->present(target);
    return mismatched;
}

// Serial upload tracking. The caller owns staging exclusively until the fence
// completes and reports every CPU write with mark().
class DirtyBufferPages {
    static constexpr VkDeviceSize pageSize = 4096;
    const VkDeviceSize size;
    std::vector<bool> dirty;

public:
    explicit DirtyBufferPages(VkDeviceSize bytes)
        : size(bytes), dirty(bytes / pageSize + (bytes % pageSize != 0)) {}

    void mark(VkDeviceSize offset, VkDeviceSize bytes) {
        if (offset > size || bytes > size - offset)
            throw std::out_of_range("Dirty write exceeds staging buffer");
        if (!bytes) return;
        const auto first = offset / pageSize;
        const auto last = (offset + bytes - 1) / pageSize;
        std::fill(dirty.begin() + first, dirty.begin() + last + 1, true);
    }

    struct Transfer { VkDeviceSize bytes; size_t regions; };

    Transfer upload(Gpu& gpu, const Buffer& staging, const Buffer& destination) {
        if (!staging.mapping || size != staging.size || size != destination.size)
            throw std::invalid_argument("Dirty upload size differs from buffer size");
        std::vector<VkBufferCopy> regions;
        VkDeviceSize copied = 0;
        for (size_t first = 0; first < dirty.size();) {
            if (!dirty[first]) {
                ++first;
                continue;
            }
            const auto next = std::find(dirty.begin() + first, dirty.end(), false);
            const auto end = size_t(next - dirty.begin());
            const auto begin = first * pageSize;
            const auto length = std::min(size - begin, (end - first) * pageSize);
            regions.push_back({begin, begin, length});
            copied += length;
            first = end;
        }
        if (regions.empty()) return {};

        if (!staging.coherent) {
            const auto atom = gpu.props.limits.nonCoherentAtomSize;
            std::vector<VkMappedMemoryRange> ranges;
            for (const auto& region : regions) {
                const auto start = region.srcOffset / atom * atom;
                const auto end = region.srcOffset + region.size;
                const auto alignedEnd = end + std::min((atom - end % atom) % atom,
                                                       staging.allocation.bytes - end);
                if (!ranges.empty() && start <= ranges.back().offset + ranges.back().size) {
                    ranges.back().size = alignedEnd - ranges.back().offset;
                } else {
                    VkMappedMemoryRange range{VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE};
                    range.memory = staging.allocation.handle;
                    range.offset = start;
                    range.size = alignedEnd - start;
                    ranges.push_back(range);
                }
            }
            VK_TRY(vkFlushMappedMemoryRanges(gpu.device, static_cast<uint32_t>(ranges.size()), ranges.data()));
        }
        gpu.submit([&](VkCommandBuffer cmd) {
            vkCmdCopyBuffer(cmd, staging.buffer, destination.buffer,
                            static_cast<uint32_t>(regions.size()), regions.data());
            barrier(cmd, VK_ACCESS_TRANSFER_READ_BIT | VK_ACCESS_TRANSFER_WRITE_BIT,
                    VK_PIPELINE_STAGE_TRANSFER_BIT);
        });
        std::fill(dirty.begin(), dirty.end(), false);
        return {copied, regions.size()};
    }
};

static void verifyDirtyUpload(Gpu& gpu, uint32_t index) {
    constexpr VkDeviceSize page = 4096;
    constexpr VkDeviceSize bytes = 1024 * page + 113;
    Buffer staging(gpu, bytes, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT);
    Buffer destination(gpu, bytes, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    Buffer readback(gpu, bytes, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT, VK_MEMORY_PROPERTY_HOST_CACHED_BIT);
    DirtyBufferPages dirty(bytes);
    std::vector<uint8_t> expected(bytes, 0x7a);
    auto* mapped = static_cast<uint8_t*>(staging.mapping);
    std::memcpy(mapped, expected.data(), bytes);
    dirty.mark(0, bytes);
    dirty.upload(gpu, staging, destination);

    const auto write = [&](VkDeviceSize offset, VkDeviceSize count, uint8_t value) {
        dirty.mark(offset, count);
        std::memset(mapped + offset, value, count);
        std::fill_n(expected.data() + offset, count, value);
    };
    write(page * 12 + 11, 5, 0x93);
    write(page * 17 - 4, 12, 0x47);
    write(page * 17 + 20, 5, 0x61);
    write(bytes - 7, 7, 0xba);
    const auto copied = dirty.upload(gpu, staging, destination);
    if (copied.bytes != 3 * page + 113 || copied.regions != 3)
        throw std::runtime_error("Dirty upload selected the wrong byte count or regions");
    // A clean upload must keep GPU contents even if unused staging bytes differ.
    std::memset(mapped, 0, bytes);
    if (dirty.upload(gpu, staging, destination).regions)
        throw std::runtime_error("Dirty upload did not retire completed regions");

    gpu.submit([&](VkCommandBuffer cmd) {
        VkBufferCopy copy{0, 0, bytes};
        vkCmdCopyBuffer(cmd, destination.buffer, readback.buffer, 1, &copy);
        barrier(cmd, VK_ACCESS_HOST_READ_BIT, VK_PIPELINE_STAGE_HOST_BIT);
    });
    readback.sync(false);
    if (std::memcmp(expected.data(), readback.mapping, bytes))
        throw std::runtime_error("Dirty upload changed unexpected GPU bytes");
    std::cout << "dirty-upload\t" << index << '\t' << gpu.props.deviceName
              << '\t' << copied.bytes << '\t' << bytes << '\t' << copied.regions << '\t' << staging.coherent << '\n';
}

static void transfer(Gpu& source, Gpu& target, int from, int to) {
    constexpr size_t bytes = 4 * 1024 * 1024;
    Buffer origin(source,bytes,VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    Buffer download(source,bytes,VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT,VK_MEMORY_PROPERTY_HOST_CACHED_BIT);
    Buffer upload(target,bytes,VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT);
    Buffer destination(target,bytes,VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    Buffer verify(target,bytes,VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT,VK_MEMORY_PROPERTY_HOST_CACHED_BIT);
    VkBufferCopy copy{0,0,bytes};
    // The destination verification copy and full CPU comparison are outside the interval.
    for (int run = 0; run < 6; ++run) {
        const uint32_t seed = 0x9327b001u + run;
        auto* initial = static_cast<uint32_t*>(download.mapping);
        for (size_t i = 0; i < bytes/4; ++i)
            initial[i] = uint32_t(i) * 0x9e3779b9u + seed;
        download.sync(true);
        source.submit([&](VkCommandBuffer cmd) {
            vkCmdCopyBuffer(cmd,download.buffer,origin.buffer,1,&copy);
            barrier(cmd,VK_ACCESS_TRANSFER_READ_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT);
        });
        std::memset(download.mapping, 0, bytes);
        download.sync(true);
        auto start = std::chrono::steady_clock::now();
        source.submit([&](VkCommandBuffer cmd) {
            vkCmdCopyBuffer(cmd,origin.buffer,download.buffer,1,&copy);
            barrier(cmd,VK_ACCESS_HOST_READ_BIT,VK_PIPELINE_STAGE_HOST_BIT);
        });
        download.sync(false);
        std::memcpy(upload.mapping, download.mapping, bytes);
        upload.sync(true);
        target.submit([&](VkCommandBuffer cmd) {
            vkCmdCopyBuffer(cmd,upload.buffer,destination.buffer,1,&copy);
            barrier(cmd,VK_ACCESS_TRANSFER_READ_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT);
        });
        auto end = std::chrono::steady_clock::now();
        target.submit([&](VkCommandBuffer cmd) {
            vkCmdCopyBuffer(cmd,destination.buffer,verify.buffer,1,&copy);
            barrier(cmd,VK_ACCESS_HOST_READ_BIT,VK_PIPELINE_STAGE_HOST_BIT);
        });
        verify.sync(false);
        auto* words = static_cast<const uint32_t*>(verify.mapping);
        for (size_t i = 0; i < bytes/4; ++i)
            if (words[i] != uint32_t(i)*0x9e3779b9u + seed)
                throw std::runtime_error("Transfer readback mismatch at word " + std::to_string(i));
        if (run) {
            double ms = std::chrono::duration<double,std::milli>(end-start).count();
            std::cout << "transfer\t" << from << '\t' << to << '\t' << bytes << '\t' << ms << '\n';
        }
    }
}

#include <atomic>
static std::atomic<unsigned> errors{};
static VKAPI_ATTR VkBool32 VKAPI_CALL debug(VkDebugUtilsMessageSeverityFlagBitsEXT severity,
        VkDebugUtilsMessageTypeFlagsEXT, const VkDebugUtilsMessengerCallbackDataEXT* data, void*) {
    if (severity >= VK_DEBUG_UTILS_MESSAGE_SEVERITY_ERROR_BIT_EXT) {
        ++errors;
        std::cerr << data->pMessage << '\n';
    }
    return VK_FALSE;
}

static void run(const std::filesystem::path& shaders, bool validation, int selected, const std::string& mode, int sourceLane) {
    const bool pipelineLibrary = mode == "vertex-library";
    const bool wave64 = mode == "wave64", mesh = mode == "mesh";
    const bool dxilDescriptors = mode == "dxil-descriptors";
    bool linkedPipeline = false;
    const bool dirtyUpload = mode == "dirty-upload", budgetTest = mode == "residency-budget";
    const bool textureCacheTest = mode == "texture-cache";
    const bool computeIndirect = mode == "indirect-compute";
    std::unique_ptr<BootWindow> window;
    const bool videoPresent = mode == "video-present";
    const bool applicationPresent = mode == "rgba-present";
    if (videoPresent || mode == "indexed-present" || applicationPresent) {
        window = std::make_unique<BootWindow>(bootWindowSize.width, bootWindowSize.height);
        if (selected < 0) selected = 0;
    }
    VkApplicationInfo ai{VK_STRUCTURE_TYPE_APPLICATION_INFO};
    ai.apiVersion = dxilDescriptors ? VK_API_VERSION_1_3 : mesh ? VK_API_VERSION_1_2 : VK_API_VERSION_1_1;
    ai.pApplicationName = "RikoGPU reference";
    VkInstanceCreateInfo ci{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
    ci.pApplicationInfo = &ai;
    VkDebugUtilsMessengerCreateInfoEXT debugInfo{VK_STRUCTURE_TYPE_DEBUG_UTILS_MESSENGER_CREATE_INFO_EXT};
    debugInfo.messageSeverity = VK_DEBUG_UTILS_MESSAGE_SEVERITY_ERROR_BIT_EXT;
    debugInfo.messageType = VK_DEBUG_UTILS_MESSAGE_TYPE_GENERAL_BIT_EXT | VK_DEBUG_UTILS_MESSAGE_TYPE_VALIDATION_BIT_EXT |
                            VK_DEBUG_UTILS_MESSAGE_TYPE_PERFORMANCE_BIT_EXT;
    debugInfo.pfnUserCallback = debug;
    const char* layer = "VK_LAYER_KHRONOS_validation";
    std::vector<const char*> extensions;
    VkValidationFeatureEnableEXT sync = VK_VALIDATION_FEATURE_ENABLE_SYNCHRONIZATION_VALIDATION_EXT;
    VkValidationFeaturesEXT features{VK_STRUCTURE_TYPE_VALIDATION_FEATURES_EXT};
    features.enabledValidationFeatureCount = 1;
    features.pEnabledValidationFeatures = &sync;
    features.pNext = &debugInfo;
    if (validation) {
        ci.enabledLayerCount = 1;
        ci.ppEnabledLayerNames = &layer;
        extensions = {VK_EXT_DEBUG_UTILS_EXTENSION_NAME, VK_EXT_VALIDATION_FEATURES_EXTENSION_NAME};
        ci.pNext = &features;
    }
    if (window) {
        extensions.push_back(VK_KHR_SURFACE_EXTENSION_NAME);
        extensions.push_back(BootWindow::extension());
    }
    ci.enabledExtensionCount = static_cast<uint32_t>(extensions.size());
    ci.ppEnabledExtensionNames = extensions.data();
    VkInstance instance{};
    VK_TRY(vkCreateInstance(&ci,nullptr,&instance));
    Cleanup cleanup;
    cleanup.calls.emplace_back([=]{ vkDestroyInstance(instance,nullptr); });
    if (validation) {
        auto create = reinterpret_cast<PFN_vkCreateDebugUtilsMessengerEXT>(vkGetInstanceProcAddr(instance,"vkCreateDebugUtilsMessengerEXT"));
        auto destroy = reinterpret_cast<PFN_vkDestroyDebugUtilsMessengerEXT>(vkGetInstanceProcAddr(instance,"vkDestroyDebugUtilsMessengerEXT"));
        if (!create || !destroy) throw std::runtime_error("Missing debug messenger");
        VkDebugUtilsMessengerEXT messenger{};
        VK_TRY(create(instance,&debugInfo,nullptr,&messenger));
        cleanup.calls.emplace_back([=]{ destroy(instance,messenger,nullptr); });
    }
    uint32_t count{};
    VkSurfaceKHR surface{};
    if (window) {
        VK_TRY(window->surface(instance, &surface));
        cleanup.calls.emplace_back([=]{ vkDestroySurfaceKHR(instance, surface, nullptr); });
    }
    VK_TRY(vkEnumeratePhysicalDevices(instance,&count,nullptr));
    if (!count || selected >= int(count)) throw std::runtime_error("Requested GPU unavailable");
    std::vector<VkPhysicalDevice> devices(count);
    VK_TRY(vkEnumeratePhysicalDevices(instance,&count,devices.data()));
    std::vector<std::unique_ptr<Gpu>> gpus(count);
    for (uint32_t i = 0; i < count; ++i) {
        if (selected >= 0 && int(i) != selected) continue;
        if (mesh && !supportsMesh(devices[i])) {
            std::cout << "mesh_unavailable\t" << i << '\n';
            continue;
        }
        VkQueueFlags requiredQueue = wave64 ? VK_QUEUE_COMPUTE_BIT : VK_QUEUE_GRAPHICS_BIT;
        if (computeIndirect) requiredQueue |= VK_QUEUE_COMPUTE_BIT;
        gpus[i] = std::make_unique<Gpu>(devices[i], requiredQueue, mesh, pipelineLibrary,
                                       budgetTest ? 3 * MiB : 0, surface, dxilDescriptors);
        auto& gpu = *gpus[i];
        if (window) {
            BootSwapchain swapchain(gpu, surface);
            const unsigned frames = videoPresent ? 2 : 1;
            for (unsigned frame = 0; frame < frames; ++frame) {
                window->pump();
                if (applicationPresent)
                    presentApplicationImage(gpu, swapchain, shaders / "application.rgba");
                else if (raster(gpu, shaders, mode, &swapchain, "video." + std::to_string(frame)))
                    throw std::runtime_error("Raster output differs from reference before presentation");
                std::cout << "present\t" << i << '\t' << frame << '\t' << gpu.props.deviceName << '\n';
                std::this_thread::sleep_for(std::chrono::milliseconds(250));
            }
            continue;
        }
        if (textureCacheTest) {
            verifyTextureCache(gpu, i);
            continue;
        }
        if (budgetTest) {
            verifyLocalBudget(gpu, i);
            continue;
        }
        if (wave64) {
            verifyWave64(gpu, shaders, i, sourceLane);
            continue;
        }
        if (dirtyUpload) {
            verifyDirtyUpload(gpu, i);
            continue;
        }
        if (pipelineLibrary) {
            std::cout << "pipeline\t" << i << '\t' << (gpu.hasPipelineLibrary ? "linked" : "monolithic") << '\n';
            linkedPipeline |= gpu.hasPipelineLibrary;
        }
        auto mismatched = raster(gpu, shaders, mode);
        std::cout << (mesh ? "mesh\t" : "raster\t") << i << '\t' << gpu.props.deviceName << '\t' << gpu.props.vendorID
                  << '\t' << gpu.props.deviceID << '\t' << mismatched << '\t' << gpu.props.driverVersion
                  << '\t' << gpu.props.apiVersion << '\n';
        if (mismatched) throw std::runtime_error("Raster output differs from analytic reference");
    }
    if (pipelineLibrary && !linkedPipeline)
        throw std::runtime_error("No requested GPU supports graphics pipeline libraries");
    if (mesh && std::none_of(gpus.begin(), gpus.end(), [](const auto& gpu) { return bool(gpu); }))
        throw std::runtime_error("No requested device supports Vulkan mesh shaders");
    for (uint32_t i = 0; mode == "raster" && i < count; ++i) if (gpus[i])
        for (uint32_t j = 0; j < count; ++j) if (gpus[j])
            transfer(*gpus[i], *gpus[j], i, j);
    for (uint32_t i = 0; i < count; ++i) if (gpus[i])
        gpus[i]->reportMemory(i);
}

int main(int argc, char** argv) {
    try {
        const std::string mode = argc >= 5 ? argv[4] : "raster";
        const bool wave64 = mode == "wave64";
        if (argc < 2 || argc > 6 ||
            (mode != "raster" && mode != "mesh" && mode != "vertex-params" &&
             mode != "vertex-library" && mode != "dirty-upload" && mode != "residency-budget" && mode != "texture-cache" && mode != "indirect" && mode != "indirect-compute" && mode != "indexed-indirect" && mode != "indexed-present" && mode != "video-frame" && mode != "video-present" && mode != "rgba-present" && mode != "dxil-descriptors" && !wave64) ||
            (argc == 6 && !wave64))
            throw std::runtime_error("rikogpu DATA_DIR [on|off] [GPU_INDEX] [mode including rgba-present] [SOURCE_LANE]");
        const bool validation = argc < 3 || std::string(argv[2]) == "on";
        const int selected = argc < 4 ? -1 : std::stoi(argv[3]);
        const int sourceLane = argc < 6 ? -1 : std::stoi(argv[5]);
        if (sourceLane < -1 || sourceLane > 63)
            throw std::runtime_error("Wave64 source lane is out of range");
        run(argv[1], validation, selected, mode, sourceLane);
        std::cout << "validation_errors\t" << errors.load() << '\n';
        return errors.load() ? 1 : 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
