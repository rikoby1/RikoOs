#if defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#endif
#include <vulkan/vulkan.h>
#include <algorithm>
#include <array>
#include <cstdint>
#include <memory>
#include <new>
#include <string_view>
#include <vector>
#include "d3d12_window.h"
#if defined(RIKO_VMA)
#define VMA_IMPLEMENTATION
#include <vk_mem_alloc.h>
#endif

#if defined(_WIN32)
#define RIKO_EXPORT extern "C" __declspec(dllexport)
#else
#define RIKO_EXPORT extern "C"
#endif

namespace {
struct Device {
    VkInstance instance{};
    VkPhysicalDevice physical{};
    VkDevice device{};
    VkQueue queue{};
    uint32_t family{};
    bool wsi{};
#if defined(RIKO_VMA)
    VmaAllocator allocator{};
#endif
    ~Device() {
#if defined(RIKO_VMA)
        if (allocator) vmaDestroyAllocator(allocator);
#endif
        if (device) vkDestroyDevice(device, nullptr);
        if (instance) vkDestroyInstance(instance, nullptr);
    }
};

struct Buffer {
    Device& device;
    VkBuffer buffer{};
#if defined(RIKO_VMA)
    VmaAllocation allocation{};
#else
    VkDeviceMemory memory{};
#endif
    void* mapped{};
    ~Buffer() {
#if defined(RIKO_VMA)
        if (mapped) vmaUnmapMemory(device.allocator, allocation);
        if (buffer) vkDestroyBuffer(device.device, buffer, nullptr);
        if (allocation) vmaFreeMemory(device.allocator, allocation);
#else
        if (mapped) vkUnmapMemory(device.device, memory);
        if (buffer) vkDestroyBuffer(device.device, buffer, nullptr);
        if (memory) vkFreeMemory(device.device, memory, nullptr);
#endif
    }
};

struct Image {
    Device& device;
    uint32_t width;
    uint32_t height;
    VkImage image{};
#if defined(RIKO_VMA)
    VmaAllocation allocation{};
#else
    VkDeviceMemory memory{};
#endif
    ~Image() {
        if (image) vkDestroyImage(device.device, image, nullptr);
#if defined(RIKO_VMA)
        if (allocation) vmaFreeMemory(device.allocator, allocation);
#else
        if (memory) vkFreeMemory(device.device, memory, nullptr);
#endif
    }
};

struct Command {
    uint32_t kind;
    const void* destination;
    uint64_t destination_offset;
    const void* source;
    uint64_t source_offset;
    uint64_t size;
    float color[4];
    float viewport[6];
    int32_t scissor[4];
    uint32_t constants[32];
    const void* sampled_image;
};

struct Pipeline {
    Device& device;
    uint32_t constant_count;
    VkRenderPass pass{};
    VkPipelineLayout layout{};
    VkPipeline pipeline{};
    VkDescriptorSetLayout descriptor_layouts[2]{};
    VkSampler sampler{};
    ~Pipeline() {
        if (pipeline) vkDestroyPipeline(device.device, pipeline, nullptr);
        if (layout) vkDestroyPipelineLayout(device.device, layout, nullptr);
        for (auto descriptor : descriptor_layouts)
            if (descriptor) vkDestroyDescriptorSetLayout(device.device, descriptor, nullptr);
        if (sampler) vkDestroySampler(device.device, sampler, nullptr);
        if (pass) vkDestroyRenderPass(device.device, pass, nullptr);
    }
};

struct ShaderModules {
    VkDevice device;
    VkShaderModule modules[2]{};
    ~ShaderModules() {
        for (auto shader : modules) if (shader) vkDestroyShaderModule(device, shader, nullptr);
    }
};

struct Submission {
    VkDevice device;
    VkCommandPool pool{};
    VkFence fence{};
    ~Submission() {
        if (fence) vkDestroyFence(device, fence, nullptr);
        if (pool) vkDestroyCommandPool(device, pool, nullptr);
    }
};

struct RenderTargets {
    VkDevice device;
    std::array<VkFramebuffer, 1024> framebuffers{};
    std::array<VkImageView, 1024> views{};
    std::array<VkImageView, 1024> sampled_views{};
    VkDescriptorPool descriptors{};
    uint32_t count{};
    ~RenderTargets() {
        if (descriptors) vkDestroyDescriptorPool(device, descriptors, nullptr);
        for (uint32_t i = 0; i < count; ++i) {
            if (framebuffers[i]) vkDestroyFramebuffer(device, framebuffers[i], nullptr);
            if (views[i]) vkDestroyImageView(device, views[i], nullptr);
            if (sampled_views[i]) vkDestroyImageView(device, sampled_views[i], nullptr);
        }
    }
};

struct Swapchain {
    Device& device;
    const NativeWindow& window;
    VkSurfaceKHR surface{};
    VkSwapchainKHR chain{};
    VkExtent2D extent{};
    std::vector<VkImage> images;
    std::vector<VkSemaphore> presented;
    Swapchain(Device& device, const NativeWindow& window) : device(device), window(window) {}
    ~Swapchain() {
        if (chain) vkQueueWaitIdle(device.queue);
        for (auto semaphore : presented) {
            if (semaphore) vkDestroySemaphore(device.device, semaphore, nullptr);
        }
        if (chain) vkDestroySwapchainKHR(device.device, chain, nullptr);
        if (surface) vkDestroySurfaceKHR(device.instance, surface, nullptr);
    }
};

VkResult begin_commands(const Device& backend, Submission& submission, VkCommandBuffer& commands) {
    VkCommandPoolCreateInfo pool{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
    pool.flags = VK_COMMAND_POOL_CREATE_TRANSIENT_BIT;
    pool.queueFamilyIndex = backend.family;
    auto result = vkCreateCommandPool(backend.device, &pool, nullptr, &submission.pool);
    if (result) return result;
    VkCommandBufferAllocateInfo allocation{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
    allocation.commandPool = submission.pool;
    allocation.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    allocation.commandBufferCount = 1;
    result = vkAllocateCommandBuffers(backend.device, &allocation, &commands);
    if (result) return result;
    VkCommandBufferBeginInfo begin{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
    begin.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
    return vkBeginCommandBuffer(commands, &begin);
}

VkResult submit_commands(const Device& backend, Submission& submission, VkCommandBuffer commands,
                         VkSemaphore signal = VK_NULL_HANDLE) {
    auto result = vkEndCommandBuffer(commands);
    if (result) return result;
    VkFenceCreateInfo fence{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    result = vkCreateFence(backend.device, &fence, nullptr, &submission.fence);
    if (result) return result;
    VkSubmitInfo submit{VK_STRUCTURE_TYPE_SUBMIT_INFO};
    submit.commandBufferCount = 1;
    submit.pCommandBuffers = &commands;
    submit.signalSemaphoreCount = signal ? 1 : 0;
    submit.pSignalSemaphores = signal ? &signal : nullptr;
    result = vkQueueSubmit(backend.queue, 1, &submit, submission.fence);
    if (result) return result;
    return vkWaitForFences(backend.device, 1, &submission.fence, VK_TRUE, UINT64_MAX);
}

VkResult bind_texture(RenderTargets& targets, const Pipeline& pso, const Image& image,
                      VkImageViewCreateInfo view, uint32_t slot, VkDescriptorSet (&sets)[2]) {
    if (!targets.descriptors) {
        const uint32_t count = static_cast<uint32_t>(targets.sampled_views.size());
        const VkDescriptorPoolSize sizes[] = {{VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE, count},
                                              {VK_DESCRIPTOR_TYPE_SAMPLER, count}};
        VkDescriptorPoolCreateInfo pool{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        pool.maxSets = 2 * count;
        pool.poolSizeCount = 2;
        pool.pPoolSizes = sizes;
        const auto result = vkCreateDescriptorPool(targets.device, &pool, nullptr, &targets.descriptors);
        if (result) return result;
    }
    view.image = image.image;
    auto result = vkCreateImageView(targets.device, &view, nullptr, &targets.sampled_views[slot]);
    if (result) return result;
    const VkDescriptorSetAllocateInfo allocate{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO, nullptr,
                                               targets.descriptors, 2, pso.descriptor_layouts};
    result = vkAllocateDescriptorSets(targets.device, &allocate, sets);
    if (result) return result;
    const VkDescriptorImageInfo texture{VK_NULL_HANDLE, targets.sampled_views[slot], VK_IMAGE_LAYOUT_GENERAL};
    const VkDescriptorImageInfo sampler{pso.sampler, VK_NULL_HANDLE, VK_IMAGE_LAYOUT_UNDEFINED};
    const VkWriteDescriptorSet writes[] = {
        {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, sets[0], 0, 0, 1, VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE, &texture},
        {VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, nullptr, sets[1], 0, 0, 1, VK_DESCRIPTOR_TYPE_SAMPLER, &sampler},
    };
    vkUpdateDescriptorSets(targets.device, 2, writes, 0, nullptr);
    return VK_SUCCESS;
}

VkResult record_draw(RenderTargets& targets, VkCommandBuffer commands, const Command& draw) {
    const auto& image = *static_cast<const Image*>(draw.destination);
    const auto& pso = *static_cast<const Pipeline*>(draw.source);
    if (targets.count >= targets.views.size()) return VK_ERROR_OUT_OF_HOST_MEMORY;
    const auto slot = targets.count++;
    VkImageViewCreateInfo view{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
    view.image = image.image;
    view.viewType = VK_IMAGE_VIEW_TYPE_2D;
    view.format = VK_FORMAT_R8G8B8A8_UNORM;
    view.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
    auto result = vkCreateImageView(targets.device, &view, nullptr, &targets.views[slot]);
    if (result) return result;
    VkDescriptorSet sets[2]{};
    if (pso.sampler) {
        if (!draw.sampled_image || draw.sampled_image == draw.destination) return VK_ERROR_INITIALIZATION_FAILED;
        result = bind_texture(targets, pso, *static_cast<const Image*>(draw.sampled_image), view, slot, sets);
        if (result) return result;
    }
    VkFramebufferCreateInfo framebuffer{VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO};
    framebuffer.renderPass = pso.pass;
    framebuffer.attachmentCount = 1;
    framebuffer.pAttachments = &targets.views[slot];
    framebuffer.width = image.width;
    framebuffer.height = image.height;
    framebuffer.layers = 1;
    result = vkCreateFramebuffer(targets.device, &framebuffer, nullptr, &targets.framebuffers[slot]);
    if (result) return result;
    VkRenderPassBeginInfo pass{VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO};
    pass.renderPass = pso.pass;
    pass.framebuffer = targets.framebuffers[slot];
    pass.renderArea.extent = {image.width, image.height};
    vkCmdBeginRenderPass(commands, &pass, VK_SUBPASS_CONTENTS_INLINE);
    vkCmdBindPipeline(commands, VK_PIPELINE_BIND_POINT_GRAPHICS, pso.pipeline);
    if (pso.sampler)
        vkCmdBindDescriptorSets(commands, VK_PIPELINE_BIND_POINT_GRAPHICS, pso.layout, 0, 2, sets, 0, nullptr);
    const auto* v = draw.viewport;
    const VkViewport viewport{v[0], v[1], v[2], v[3], v[4], v[5]};
    vkCmdSetViewport(commands, 0, 1, &viewport);
    const auto* r = draw.scissor;
    const VkRect2D scissor{{r[0], r[1]}, {uint32_t(r[2] - r[0]), uint32_t(r[3] - r[1])}};
    vkCmdSetScissor(commands, 0, 1, &scissor);
    vkCmdPushConstants(commands, pso.layout, VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT,
                       0, pso.constant_count * sizeof(uint32_t), draw.constants);
    vkCmdDraw(commands, static_cast<uint32_t>(draw.size), 1, static_cast<uint32_t>(draw.source_offset), 0);
    vkCmdEndRenderPass(commands);
    return VK_SUCCESS;
}
}

RIKO_EXPORT void* riko_d3d_device_create(uint32_t adapter, uint32_t wsi, int32_t* result) noexcept {
    try {
        auto backend = std::make_unique<Device>();
        VkInstanceCreateInfo instance{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
#if defined(RIKO_VMA)
        VkApplicationInfo application{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        application.apiVersion = VK_API_VERSION_1_1;
        instance.pApplicationInfo = &application;
#endif
#if defined(RIKO_DXGI_WSI)
        const char* surfaces[] = {VK_KHR_SURFACE_EXTENSION_NAME, NativeWindow::surface_extension};
        if (wsi) {
            instance.enabledExtensionCount = 2;
            instance.ppEnabledExtensionNames = surfaces;
        }
#else
        if (wsi) {
            *result = VK_ERROR_EXTENSION_NOT_PRESENT;
            return nullptr;
        }
#endif
        *result = vkCreateInstance(&instance, nullptr, &backend->instance);
        if (*result) return nullptr;
        uint32_t count{};
        *result = vkEnumeratePhysicalDevices(backend->instance, &count, nullptr);
        if (*result) return nullptr;
        if (adapter >= count || count > 64) {
            *result = VK_ERROR_INITIALIZATION_FAILED;
            return nullptr;
        }
        std::vector<VkPhysicalDevice> devices(count);
        *result = vkEnumeratePhysicalDevices(backend->instance, &count, devices.data());
        if (*result || adapter >= count) {
            if (!*result) *result = VK_ERROR_INITIALIZATION_FAILED;
            return nullptr;
        }
        backend->physical = devices[adapter];
        vkGetPhysicalDeviceQueueFamilyProperties(backend->physical, &count, nullptr);
        if (!count || count > 256) {
            *result = VK_ERROR_INITIALIZATION_FAILED;
            return nullptr;
        }
        std::vector<VkQueueFamilyProperties> families(count);
        vkGetPhysicalDeviceQueueFamilyProperties(backend->physical, &count, families.data());
        uint32_t family = 0;
        while (family < count && !(families[family].queueFlags & VK_QUEUE_GRAPHICS_BIT)) ++family;
        if (family == count) {
            *result = VK_ERROR_FEATURE_NOT_PRESENT;
            return nullptr;
        }
        backend->family = family;
        const float priority = 1.0f;
        VkDeviceQueueCreateInfo queue{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        queue.queueFamilyIndex = family;
        queue.queueCount = 1;
        queue.pQueuePriorities = &priority;
        VkDeviceCreateInfo device{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        device.queueCreateInfoCount = 1;
        device.pQueueCreateInfos = &queue;
        const char* names[2]{};
        if (wsi) names[device.enabledExtensionCount++] = VK_KHR_SWAPCHAIN_EXTENSION_NAME;
#if defined(RIKO_VMA)
        VkPhysicalDeviceProperties properties{};
        vkGetPhysicalDeviceProperties(backend->physical, &properties);
        if (properties.apiVersion < VK_API_VERSION_1_1) {
            *result = VK_ERROR_FEATURE_NOT_PRESENT;
            return nullptr;
        }
        uint32_t extension_count{};
        *result = vkEnumerateDeviceExtensionProperties(backend->physical, nullptr, &extension_count, nullptr);
        if (*result) return nullptr;
        std::vector<VkExtensionProperties> extensions(extension_count);
        *result = vkEnumerateDeviceExtensionProperties(backend->physical, nullptr, &extension_count, extensions.data());
        if (*result) return nullptr;
        const bool budget = std::any_of(extensions.begin(), extensions.end(), [](const auto& ext) {
            return std::string_view(ext.extensionName) == VK_EXT_MEMORY_BUDGET_EXTENSION_NAME;
        });
        if (budget) names[device.enabledExtensionCount++] = VK_EXT_MEMORY_BUDGET_EXTENSION_NAME;
#endif
        device.ppEnabledExtensionNames = names;
        *result = vkCreateDevice(backend->physical, &device, nullptr, &backend->device);
        if (*result) return nullptr;
#if defined(RIKO_VMA)
        VmaAllocatorCreateInfo allocator{};
        allocator.flags = budget ? VMA_ALLOCATOR_CREATE_EXT_MEMORY_BUDGET_BIT : 0;
        allocator.physicalDevice = backend->physical;
        allocator.device = backend->device;
        allocator.instance = backend->instance;
        allocator.vulkanApiVersion = VK_API_VERSION_1_1;
        allocator.preferredLargeHeapBlockSize = 32ull << 20;
        *result = vmaCreateAllocator(&allocator, &backend->allocator);
        if (*result) return nullptr;
#endif
        vkGetDeviceQueue(backend->device, family, 0, &backend->queue);
        if (!backend->queue) {
            *result = VK_ERROR_INITIALIZATION_FAILED;
            return nullptr;
        }
        backend->wsi = wsi != 0;
        return backend.release();
    } catch (const std::bad_alloc&) {
        *result = VK_ERROR_OUT_OF_HOST_MEMORY;
        return nullptr;
    }
}

RIKO_EXPORT void riko_d3d_device_destroy(void* device) noexcept { delete static_cast<Device*>(device); }

RIKO_EXPORT void* riko_d3d_buffer_create(void* device, uint64_t size, uint64_t limit,
                                        uint64_t* usage, int32_t* result) noexcept {
    auto backend = std::unique_ptr<Buffer>(new (std::nothrow) Buffer{*static_cast<Device*>(device)});
    if (!backend) {
        *result = VK_ERROR_OUT_OF_HOST_MEMORY;
        return nullptr;
    }
    VkBufferCreateInfo buffer{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
    buffer.size = size;
    buffer.usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT;
    *result = vkCreateBuffer(backend->device.device, &buffer, nullptr, &backend->buffer);
    if (*result) return nullptr;
    VkMemoryRequirements requirements{};
    vkGetBufferMemoryRequirements(backend->device.device, backend->buffer, &requirements);
    if (requirements.size > limit) {
        *result = VK_ERROR_OUT_OF_DEVICE_MEMORY;
        return nullptr;
    }
    constexpr auto flags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
#if defined(RIKO_VMA)
    VmaAllocationCreateInfo allocation{};
    allocation.flags = VMA_ALLOCATION_CREATE_WITHIN_BUDGET_BIT;
    allocation.requiredFlags = flags;
    *result = vmaAllocateMemoryForBuffer(backend->device.allocator, backend->buffer, &allocation,
                                         &backend->allocation, nullptr);
    if (!*result) *result = vmaBindBufferMemory(backend->device.allocator, backend->allocation, backend->buffer);
#else
    VkPhysicalDeviceMemoryProperties memory{};
    vkGetPhysicalDeviceMemoryProperties(backend->device.physical, &memory);
    uint32_t type = 0;
    while (type < memory.memoryTypeCount &&
           (!(requirements.memoryTypeBits & (1u << type)) || (memory.memoryTypes[type].propertyFlags & flags) != flags))
        ++type;
    if (type == memory.memoryTypeCount) {
        *result = VK_ERROR_FEATURE_NOT_PRESENT;
        return nullptr;
    }
    VkMemoryAllocateInfo allocation{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
    allocation.allocationSize = requirements.size;
    allocation.memoryTypeIndex = type;
    *result = vkAllocateMemory(backend->device.device, &allocation, nullptr, &backend->memory);
    if (*result) return nullptr;
    *result = vkBindBufferMemory(backend->device.device, backend->buffer, backend->memory, 0);
#endif
    if (*result) return nullptr;
    *usage = requirements.size;
    return backend.release();
}

RIKO_EXPORT void* riko_d3d_buffer_map(void* buffer, int32_t* result) noexcept {
    auto& backend = *static_cast<Buffer*>(buffer);
    *result = VK_SUCCESS;
    if (!backend.mapped) {
        void* mapped{};
#if defined(RIKO_VMA)
        *result = vmaMapMemory(backend.device.allocator, backend.allocation, &mapped);
#else
        *result = vkMapMemory(backend.device.device, backend.memory, 0, VK_WHOLE_SIZE, 0, &mapped);
#endif
        if (*result) return nullptr;
        backend.mapped = mapped;
    }
    return backend.mapped;
}

RIKO_EXPORT void riko_d3d_buffer_unmap(void* buffer) noexcept {
    auto& backend = *static_cast<Buffer*>(buffer);
    if (backend.mapped) {
#if defined(RIKO_VMA)
        vmaUnmapMemory(backend.device.allocator, backend.allocation);
#else
        vkUnmapMemory(backend.device.device, backend.memory);
#endif
        backend.mapped = nullptr;
    }
}

RIKO_EXPORT void riko_d3d_buffer_destroy(void* buffer) noexcept { delete static_cast<Buffer*>(buffer); }

RIKO_EXPORT void* riko_d3d_image_create(void* device, uint32_t width, uint32_t height, uint64_t limit,
                                       uint64_t* usage, int32_t* result) noexcept {
    auto image = std::unique_ptr<Image>(new (std::nothrow) Image{*static_cast<Device*>(device), width, height});
    if (!image) {
        *result = VK_ERROR_OUT_OF_HOST_MEMORY;
        return nullptr;
    }
    VkImageCreateInfo create{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
    create.imageType = VK_IMAGE_TYPE_2D;
    create.format = VK_FORMAT_R8G8B8A8_UNORM;
    create.extent = {width, height, 1};
    create.mipLevels = create.arrayLayers = 1;
    create.samples = VK_SAMPLE_COUNT_1_BIT;
    create.tiling = VK_IMAGE_TILING_OPTIMAL;
    create.usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT |
                   VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_SAMPLED_BIT;
    *result = vkCreateImage(image->device.device, &create, nullptr, &image->image);
    if (*result) return nullptr;
    VkMemoryRequirements requirements{};
    vkGetImageMemoryRequirements(image->device.device, image->image, &requirements);
    if (requirements.size > limit) {
        *result = VK_ERROR_OUT_OF_DEVICE_MEMORY;
        return nullptr;
    }
#if defined(RIKO_VMA)
    VmaAllocationCreateInfo allocation{};
    allocation.flags = VMA_ALLOCATION_CREATE_WITHIN_BUDGET_BIT;
    allocation.requiredFlags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
    *result = vmaAllocateMemoryForImage(image->device.allocator, image->image, &allocation,
                                        &image->allocation, nullptr);
    if (!*result) *result = vmaBindImageMemory(image->device.allocator, image->allocation, image->image);
#else
    VkPhysicalDeviceMemoryProperties memory{};
    vkGetPhysicalDeviceMemoryProperties(image->device.physical, &memory);
    uint32_t index = 0;
    while (index < memory.memoryTypeCount &&
           (!(requirements.memoryTypeBits & (1u << index)) ||
            !(memory.memoryTypes[index].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT))) ++index;
    if (index == memory.memoryTypeCount) {
        *result = VK_ERROR_FEATURE_NOT_PRESENT;
        return nullptr;
    }
    const VkMemoryAllocateInfo allocation{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, nullptr,
                                          requirements.size, index};
    *result = vkAllocateMemory(image->device.device, &allocation, nullptr, &image->memory);
    if (*result) return nullptr;
    *result = vkBindImageMemory(image->device.device, image->image, image->memory, 0);
#endif
    if (*result) return nullptr;
    *usage = requirements.size;
    return image.release();
}

RIKO_EXPORT void riko_d3d_image_destroy(void* image) noexcept { delete static_cast<Image*>(image); }

static void* create_pipeline(void* device, const uint32_t* vertex, uint32_t vertex_size,
                             const uint32_t* fragment, uint32_t fragment_size, uint32_t constants,
                             bool sampled, int32_t* result) noexcept {
    auto& gpu = *static_cast<Device*>(device);
    auto pso = std::unique_ptr<Pipeline>(new (std::nothrow) Pipeline{gpu, constants});
    if (!pso) {
        *result = VK_ERROR_OUT_OF_HOST_MEMORY;
        return nullptr;
    }
    ShaderModules shaders{gpu.device};
    const uint32_t* data[] = {vertex, fragment};
    const uint32_t sizes[] = {vertex_size, fragment_size};
    for (uint32_t i = 0; i < 2; ++i) {
        const VkShaderModuleCreateInfo module{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO, nullptr, 0,
                                             sizes[i], data[i]};
        *result = vkCreateShaderModule(gpu.device, &module, nullptr, &shaders.modules[i]);
        if (*result) return nullptr;
    }
    VkAttachmentDescription attachment{};
    attachment.format = VK_FORMAT_R8G8B8A8_UNORM;
    attachment.samples = VK_SAMPLE_COUNT_1_BIT;
    attachment.loadOp = VK_ATTACHMENT_LOAD_OP_LOAD;
    attachment.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    attachment.stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
    attachment.stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
    attachment.initialLayout = attachment.finalLayout = VK_IMAGE_LAYOUT_GENERAL;
    const VkAttachmentReference target{0, VK_IMAGE_LAYOUT_GENERAL};
    VkSubpassDescription subpass{};
    subpass.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS;
    subpass.colorAttachmentCount = 1;
    subpass.pColorAttachments = &target;
    VkRenderPassCreateInfo pass{VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO};
    pass.attachmentCount = 1;
    pass.pAttachments = &attachment;
    pass.subpassCount = 1;
    pass.pSubpasses = &subpass;
    *result = vkCreateRenderPass(gpu.device, &pass, nullptr, &pso->pass);
    if (*result) return nullptr;
    const VkPushConstantRange range{VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT,
                                    0, constants * uint32_t(sizeof(uint32_t))};
    VkPipelineLayoutCreateInfo layout{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
    layout.pushConstantRangeCount = 1;
    layout.pPushConstantRanges = &range;
    if (sampled) {
        VkDescriptorSetLayoutCreateInfo info{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        VkDescriptorSetLayoutBinding binding{0, VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE, 1,
                                             VK_SHADER_STAGE_FRAGMENT_BIT, nullptr};
        info.bindingCount = 1;
        info.pBindings = &binding;
        *result = vkCreateDescriptorSetLayout(gpu.device, &info, nullptr, &pso->descriptor_layouts[0]);
        if (*result) return nullptr;
        binding.descriptorType = VK_DESCRIPTOR_TYPE_SAMPLER;
        *result = vkCreateDescriptorSetLayout(gpu.device, &info, nullptr, &pso->descriptor_layouts[1]);
        if (*result) return nullptr;
        VkSamplerCreateInfo sampler{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
        sampler.magFilter = sampler.minFilter = VK_FILTER_NEAREST;
        sampler.mipmapMode = VK_SAMPLER_MIPMAP_MODE_NEAREST;
        sampler.addressModeU = sampler.addressModeV = sampler.addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
        *result = vkCreateSampler(gpu.device, &sampler, nullptr, &pso->sampler);
        if (*result) return nullptr;
        layout.setLayoutCount = 2;
        layout.pSetLayouts = pso->descriptor_layouts;
    }
    *result = vkCreatePipelineLayout(gpu.device, &layout, nullptr, &pso->layout);
    if (*result) return nullptr;
    const VkPipelineShaderStageCreateInfo stages[] = {
        {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, nullptr, 0, VK_SHADER_STAGE_VERTEX_BIT,
         shaders.modules[0], "main", nullptr},
        {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, nullptr, 0, VK_SHADER_STAGE_FRAGMENT_BIT,
         shaders.modules[1], "main", nullptr},
    };
    const VkPipelineVertexInputStateCreateInfo vertex_input{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
    VkPipelineInputAssemblyStateCreateInfo assembly{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
    assembly.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;
    VkPipelineViewportStateCreateInfo viewport{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
    viewport.viewportCount = viewport.scissorCount = 1;
    VkPipelineRasterizationStateCreateInfo raster{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
    raster.polygonMode = VK_POLYGON_MODE_FILL;
    raster.cullMode = VK_CULL_MODE_NONE;
    raster.frontFace = VK_FRONT_FACE_COUNTER_CLOCKWISE;
    raster.lineWidth = 1;
    VkPipelineMultisampleStateCreateInfo samples{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
    samples.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;
    VkPipelineColorBlendAttachmentState color{};
    color.colorWriteMask = VK_COLOR_COMPONENT_R_BIT | VK_COLOR_COMPONENT_G_BIT |
                           VK_COLOR_COMPONENT_B_BIT | VK_COLOR_COMPONENT_A_BIT;
    VkPipelineColorBlendStateCreateInfo blend{VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO};
    blend.attachmentCount = 1;
    blend.pAttachments = &color;
    const VkDynamicState states[] = {VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR};
    VkPipelineDynamicStateCreateInfo dynamic{VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO};
    dynamic.dynamicStateCount = 2;
    dynamic.pDynamicStates = states;
    VkGraphicsPipelineCreateInfo create{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
    create.stageCount = 2;
    create.pStages = stages;
    create.pVertexInputState = &vertex_input;
    create.pInputAssemblyState = &assembly;
    create.pViewportState = &viewport;
    create.pRasterizationState = &raster;
    create.pMultisampleState = &samples;
    create.pColorBlendState = &blend;
    create.pDynamicState = &dynamic;
    create.layout = pso->layout;
    create.renderPass = pso->pass;
    *result = vkCreateGraphicsPipelines(gpu.device, VK_NULL_HANDLE, 1, &create, nullptr, &pso->pipeline);
    return *result ? nullptr : pso.release();
}

RIKO_EXPORT void* riko_d3d_pipeline_create(void* device, const uint32_t* vertex, uint32_t vs_size,
                                          const uint32_t* fragment, uint32_t ps_size, uint32_t constants,
                                          int32_t* result) noexcept {
    return create_pipeline(device, vertex, vs_size, fragment, ps_size, constants, false, result);
}

RIKO_EXPORT void* riko_d3d_sampled_pipeline_create(void* device, const uint32_t* vertex, uint32_t vs_size,
                                                  const uint32_t* fragment, uint32_t ps_size, uint32_t constants,
                                                  int32_t* result) noexcept {
    return create_pipeline(device, vertex, vs_size, fragment, ps_size, constants, true, result);
}

RIKO_EXPORT void riko_d3d_pipeline_destroy(void* pipeline) noexcept { delete static_cast<Pipeline*>(pipeline); }

RIKO_EXPORT int32_t riko_d3d_submit_commands(void* device, const Command* batch, uint32_t count) noexcept {
    const auto& backend = *static_cast<Device*>(device);
    RenderTargets targets{backend.device};
    Submission submission{backend.device};
    VkCommandBuffer commands{};
    auto result = begin_commands(backend, submission, commands);
    if (result) return result;
    const VkImageSubresourceRange color_range{VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
    for (uint32_t i = 0; i < count; ++i) {
        const auto& command = batch[i];
        switch (command.kind) {
        case 0: {
            const VkBufferCopy region{command.source_offset, command.destination_offset, command.size};
            vkCmdCopyBuffer(commands, static_cast<const Buffer*>(command.source)->buffer,
                            static_cast<const Buffer*>(command.destination)->buffer, 1, &region);
            break;
        }
        case 1: {
            VkImageMemoryBarrier initialize{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
            initialize.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT | VK_ACCESS_TRANSFER_READ_BIT;
            initialize.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED;
            initialize.newLayout = VK_IMAGE_LAYOUT_GENERAL;
            initialize.srcQueueFamilyIndex = initialize.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
            initialize.image = static_cast<const Image*>(command.destination)->image;
            initialize.subresourceRange = color_range;
            vkCmdPipelineBarrier(commands, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT,
                                 0, 0, nullptr, 0, nullptr, 1, &initialize);
            break;
        }
        case 2: {
            const VkClearColorValue color{{command.color[0], command.color[1], command.color[2], command.color[3]}};
            vkCmdClearColorImage(commands, static_cast<const Image*>(command.destination)->image,
                                 VK_IMAGE_LAYOUT_GENERAL, &color, 1, &color_range);
            break;
        }
        case 3: {
            const auto& source = *static_cast<const Image*>(command.source);
            VkBufferImageCopy region{};
            region.bufferOffset = command.destination_offset;
            region.bufferRowLength = static_cast<uint32_t>(command.size / 4);
            region.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
            region.imageExtent = {source.width, source.height, 1};
            vkCmdCopyImageToBuffer(commands, source.image, VK_IMAGE_LAYOUT_GENERAL,
                                   static_cast<const Buffer*>(command.destination)->buffer, 1, &region);
            break;
        }
        case 4:
            result = record_draw(targets, commands, command);
            if (result) return result;
            break;
        case 5: {
            const auto& destination = *static_cast<const Image*>(command.destination);
            const auto& source = *static_cast<const Buffer*>(command.source);
            VkBufferImageCopy region{};
            region.bufferOffset = command.source_offset;
            region.bufferRowLength = static_cast<uint32_t>(command.size / 4);
            region.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
            region.imageExtent = {destination.width, destination.height, 1};
            vkCmdCopyBufferToImage(commands, source.buffer, destination.image, VK_IMAGE_LAYOUT_GENERAL, 1, &region);
            break;
        }
        default:
            return VK_ERROR_INITIALIZATION_FAILED;
        }
        constexpr auto stages = VK_PIPELINE_STAGE_TRANSFER_BIT | VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT |
                                VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT;
        constexpr auto writes = VK_ACCESS_TRANSFER_WRITE_BIT | VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT;
        const VkMemoryBarrier order{VK_STRUCTURE_TYPE_MEMORY_BARRIER, nullptr, writes,
                                    writes | VK_ACCESS_TRANSFER_READ_BIT | VK_ACCESS_COLOR_ATTACHMENT_READ_BIT |
                                    VK_ACCESS_SHADER_READ_BIT};
        vkCmdPipelineBarrier(commands, stages, stages,
                             0, 1, &order, 0, nullptr, 0, nullptr);
    }
    const VkMemoryBarrier readback{VK_STRUCTURE_TYPE_MEMORY_BARRIER, nullptr,
                                   VK_ACCESS_TRANSFER_WRITE_BIT, VK_ACCESS_HOST_READ_BIT};
    vkCmdPipelineBarrier(commands, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_HOST_BIT,
                         0, 1, &readback, 0, nullptr, 0, nullptr);
    return submit_commands(backend, submission, commands);
}

RIKO_EXPORT void* riko_d3d_window_create(uint32_t width, uint32_t height, int32_t* result) noexcept {
    auto window = std::unique_ptr<NativeWindow>(new (std::nothrow) NativeWindow{});
    *result = !window ? VK_ERROR_OUT_OF_HOST_MEMORY : window->open(width, height) ? VK_SUCCESS
                                                                                 : VK_ERROR_INITIALIZATION_FAILED;
    return *result ? nullptr : window.release();
}

RIKO_EXPORT void riko_d3d_window_destroy(void* window) noexcept { delete static_cast<NativeWindow*>(window); }

RIKO_EXPORT void* riko_d3d_swapchain_create(void* device, void* window, uint32_t width, uint32_t height,
                                          uint32_t buffers, int32_t* result) noexcept {
    auto& gpu = *static_cast<Device*>(device);
    if (!gpu.wsi) {
        *result = VK_ERROR_EXTENSION_NOT_PRESENT;
        return nullptr;
    }
    try {
        auto data = std::make_unique<Swapchain>(gpu, *static_cast<NativeWindow*>(window));
        *result = data->window.surface(gpu.instance, &data->surface);
        if (*result) return nullptr;
        VkBool32 supported{};
        *result = vkGetPhysicalDeviceSurfaceSupportKHR(gpu.physical, gpu.family, data->surface, &supported);
        if (*result || !supported) {
            if (!*result) *result = VK_ERROR_FEATURE_NOT_PRESENT;
            return nullptr;
        }
        VkSurfaceCapabilitiesKHR caps{};
        *result = vkGetPhysicalDeviceSurfaceCapabilitiesKHR(gpu.physical, data->surface, &caps);
        if (*result) return nullptr;
        data->extent = caps.currentExtent.width == UINT32_MAX ? VkExtent2D{width, height} : caps.currentExtent;
        if (!(caps.supportedUsageFlags & VK_IMAGE_USAGE_TRANSFER_DST_BIT) ||
            !(caps.supportedCompositeAlpha & VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR) ||
            data->extent.width < caps.minImageExtent.width || data->extent.width > caps.maxImageExtent.width ||
            data->extent.height < caps.minImageExtent.height || data->extent.height > caps.maxImageExtent.height ||
            (caps.maxImageCount && buffers > caps.maxImageCount)) {
            *result = VK_ERROR_FEATURE_NOT_PRESENT;
            return nullptr;
        }
        uint32_t count{};
        *result = vkGetPhysicalDeviceSurfaceFormatsKHR(gpu.physical, data->surface, &count, nullptr);
        if (*result || !count) {
            if (!*result) *result = VK_ERROR_FORMAT_NOT_SUPPORTED;
            return nullptr;
        }
        std::vector<VkSurfaceFormatKHR> formats(count);
        *result = vkGetPhysicalDeviceSurfaceFormatsKHR(gpu.physical, data->surface, &count, formats.data());
        if (*result) return nullptr;
        const auto format = std::find_if(formats.begin(), formats.end(), [&](const auto& item) {
            if (item.colorSpace != VK_COLOR_SPACE_SRGB_NONLINEAR_KHR ||
                (item.format != VK_FORMAT_B8G8R8A8_UNORM && item.format != VK_FORMAT_R8G8B8A8_UNORM)) return false;
            VkFormatProperties props{};
            vkGetPhysicalDeviceFormatProperties(gpu.physical, item.format, &props);
            return (props.optimalTilingFeatures & VK_FORMAT_FEATURE_BLIT_DST_BIT) != 0;
        });
        VkFormatProperties source{};
        vkGetPhysicalDeviceFormatProperties(gpu.physical, VK_FORMAT_R8G8B8A8_UNORM, &source);
        if (format == formats.end() || !(source.optimalTilingFeatures & VK_FORMAT_FEATURE_BLIT_SRC_BIT)) {
            *result = VK_ERROR_FORMAT_NOT_SUPPORTED;
            return nullptr;
        }
        VkSwapchainCreateInfoKHR info{VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR};
        info.surface = data->surface;
        info.minImageCount = std::max(buffers, caps.minImageCount);
        info.imageFormat = format->format;
        info.imageColorSpace = format->colorSpace;
        info.imageExtent = data->extent;
        info.imageArrayLayers = 1;
        info.imageUsage = VK_IMAGE_USAGE_TRANSFER_DST_BIT;
        info.preTransform = caps.currentTransform;
        info.compositeAlpha = VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR;
        info.presentMode = VK_PRESENT_MODE_FIFO_KHR;
        info.clipped = VK_TRUE;
        *result = vkCreateSwapchainKHR(gpu.device, &info, nullptr, &data->chain);
        if (*result) return nullptr;
        *result = vkGetSwapchainImagesKHR(gpu.device, data->chain, &count, nullptr);
        if (*result) return nullptr;
        data->images.resize(count);
        *result = vkGetSwapchainImagesKHR(gpu.device, data->chain, &count, data->images.data());
        if (*result) return nullptr;
        data->presented.resize(count);
        const VkSemaphoreCreateInfo info_semaphore{VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO};
        for (auto& semaphore : data->presented) {
            *result = vkCreateSemaphore(gpu.device, &info_semaphore, nullptr, &semaphore);
            if (*result) return nullptr;
        }
        return data.release();
    } catch (const std::bad_alloc&) {
        *result = VK_ERROR_OUT_OF_HOST_MEMORY;
        return nullptr;
    }
}

RIKO_EXPORT void riko_d3d_swapchain_destroy(void* chain) noexcept { delete static_cast<Swapchain*>(chain); }

RIKO_EXPORT int32_t riko_d3d_swapchain_present(void* chain, void* image) noexcept {
    auto& swap = *static_cast<Swapchain*>(chain);
    if (!swap.window.open_for_present()) return VK_ERROR_SURFACE_LOST_KHR;
    auto& gpu = swap.device;
    const auto& source = *static_cast<Image*>(image);
    Submission acquire{gpu.device};
    VkFenceCreateInfo fence{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    auto result = vkCreateFence(gpu.device, &fence, nullptr, &acquire.fence);
    if (result) return result;
    uint32_t index{};
    result = vkAcquireNextImageKHR(gpu.device, swap.chain, 5'000'000'000, VK_NULL_HANDLE, acquire.fence, &index);
    if (result != VK_SUCCESS && result != VK_SUBOPTIMAL_KHR) return result;
    result = vkWaitForFences(gpu.device, 1, &acquire.fence, VK_TRUE, UINT64_MAX);
    if (result) return result;
    Submission submission{gpu.device};
    VkCommandBuffer commands{};
    result = begin_commands(gpu, submission, commands);
    if (result) return result;
    VkImageMemoryBarrier layout{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
    layout.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    layout.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
    layout.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
    layout.srcQueueFamilyIndex = layout.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    layout.image = swap.images[index];
    layout.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
    const VkMemoryBarrier read_source{VK_STRUCTURE_TYPE_MEMORY_BARRIER, nullptr,
                                      VK_ACCESS_TRANSFER_WRITE_BIT | VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,
                                      VK_ACCESS_TRANSFER_READ_BIT};
    vkCmdPipelineBarrier(commands, VK_PIPELINE_STAGE_TRANSFER_BIT | VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,
                         VK_PIPELINE_STAGE_TRANSFER_BIT,
                         0, 1, &read_source, 0, nullptr, 1, &layout);
    VkImageBlit region{};
    region.srcSubresource = region.dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
    region.srcOffsets[1] = {int32_t(source.width), int32_t(source.height), 1};
    region.dstOffsets[1] = {int32_t(swap.extent.width), int32_t(swap.extent.height), 1};
    vkCmdBlitImage(commands, source.image, VK_IMAGE_LAYOUT_GENERAL, layout.image, layout.newLayout,
                   1, &region, VK_FILTER_NEAREST);
    layout.oldLayout = layout.newLayout;
    layout.newLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;
    layout.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
    layout.dstAccessMask = 0;
    vkCmdPipelineBarrier(commands, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,
                         0, 0, nullptr, 0, nullptr, 1, &layout);
    result = submit_commands(gpu, submission, commands, swap.presented[index]);
    if (result) return result;
    VkPresentInfoKHR present{VK_STRUCTURE_TYPE_PRESENT_INFO_KHR};
    present.waitSemaphoreCount = present.swapchainCount = 1;
    present.pWaitSemaphores = &swap.presented[index];
    present.pSwapchains = &swap.chain;
    present.pImageIndices = &index;
    result = vkQueuePresentKHR(gpu.queue, &present);
    return result == VK_SUBOPTIMAL_KHR ? VK_SUCCESS : result;
}

RIKO_EXPORT void* riko_d3d_signal_create(void* device, int32_t* result) noexcept {
    auto& gpu = *static_cast<Device*>(device);
    auto signal = std::unique_ptr<Submission>(new (std::nothrow) Submission{gpu.device});
    if (!signal) {
        *result = VK_ERROR_OUT_OF_HOST_MEMORY;
        return nullptr;
    }
    const VkFenceCreateInfo create{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    *result = vkCreateFence(gpu.device, &create, nullptr, &signal->fence);
    if (*result) return nullptr;
    // A zero-submit Vulkan fence follows all preceding operations on this queue.
    *result = vkQueueSubmit(gpu.queue, 0, nullptr, signal->fence);
    return *result ? nullptr : signal.release();
}

RIKO_EXPORT int32_t riko_d3d_signal_wait(void* handle, uint64_t timeout) noexcept {
    const auto& signal = *static_cast<Submission*>(handle);
    if (!timeout) return vkGetFenceStatus(signal.device, signal.fence);
    return vkWaitForFences(signal.device, 1, &signal.fence, VK_TRUE, timeout);
}

RIKO_EXPORT void riko_d3d_signal_destroy(void* handle) noexcept {
    auto signal = std::unique_ptr<Submission>(static_cast<Submission*>(handle));
    vkWaitForFences(signal->device, 1, &signal->fence, VK_TRUE, UINT64_MAX);
}
