#include <dxil_spirv_c.h>

#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
struct Binding {
    dxil_spv_resource_kind kind;
    unsigned space, reg, count, set, slot;
};

dxil_spv_bool bind(const Binding& expected, const dxil_spv_d3d_binding& actual,
                   dxil_spv_vulkan_binding& output) {
    if (actual.stage != DXIL_SPV_STAGE_PIXEL || actual.kind != expected.kind ||
        actual.register_space != expected.space || actual.register_index != expected.reg ||
        actual.range_size != expected.count) {
        std::cerr << "Unsupported DXIL descriptor: kind " << actual.kind << ", space "
                  << actual.register_space << ", register " << actual.register_index
                  << ", count " << actual.range_size << '\n';
        return DXIL_SPV_FALSE;
    }
    output = {};
    output.set = expected.set;
    output.binding = expected.slot;
    return DXIL_SPV_TRUE;
}

dxil_spv_bool texture(void*, const dxil_spv_d3d_binding* input, dxil_spv_srv_vulkan_binding* output) {
    *output = {};
    return bind({DXIL_SPV_RESOURCE_KIND_TEXTURE_2D, 0, 2, 2, 0, 2}, *input, output->buffer_binding);
}

dxil_spv_bool sampler(void*, const dxil_spv_d3d_binding* input, dxil_spv_vulkan_binding* output) {
    return bind({DXIL_SPV_RESOURCE_KIND_SAMPLER, 1, 0, 1, 1, 0}, *input, *output);
}

dxil_spv_bool uniform(void*, const dxil_spv_d3d_binding* input, dxil_spv_cbv_vulkan_binding* output) {
    *output = {};
    return bind({DXIL_SPV_RESOURCE_KIND_CONSTANT_BUFFER, 2, 0, 1, 2, 0}, *input,
                output->vulkan.uniform_binding);
}

dxil_spv_bool unsupported_uav(void*, const dxil_spv_uav_d3d_binding*, dxil_spv_uav_vulkan_binding*) {
    std::cerr << "UAVs are outside the sampled raster descriptor layout\n";
    return DXIL_SPV_FALSE;
}

void check(dxil_spv_result result, const char* operation) {
    if (result != DXIL_SPV_SUCCESS)
        throw std::runtime_error(std::string(operation) + " failed (" + std::to_string(result) + ')');
}

void translate(const std::filesystem::path& input, const std::filesystem::path& output) {
    unsigned major, minor, patch;
    dxil_spv_get_version(&major, &minor, &patch);
    if (major != DXIL_SPV_API_VERSION_MAJOR || minor != DXIL_SPV_API_VERSION_MINOR)
        throw std::runtime_error("dxil-spirv library ABI does not match the build header");
    const auto size = std::filesystem::file_size(input);
    if (size < 32 || size > 8192)
        throw std::runtime_error("DXIL container size outside the supported range");
    std::vector<char> bytes(static_cast<size_t>(size));
    std::ifstream file(input, std::ios::binary);
    if (!file.read(bytes.data(), static_cast<std::streamsize>(bytes.size())))
        throw std::runtime_error("Cannot read the DXIL container");
    dxil_spv_parsed_blob parsed{};
    check(dxil_spv_parse_dxil_blob(bytes.data(), bytes.size(), &parsed), "DXIL parse");
    const std::unique_ptr<dxil_spv_parsed_blob_s, decltype(&dxil_spv_parsed_blob_free)>
        parsed_owner(parsed, dxil_spv_parsed_blob_free);
    if (dxil_spv_parsed_blob_get_shader_stage(parsed) != DXIL_SPV_STAGE_PIXEL)
        throw std::runtime_error("The sampled raster layout expects a pixel shader");
    dxil_spv_converter converter{};
    check(dxil_spv_create_converter(parsed, &converter), "DXIL converter creation");
    const std::unique_ptr<dxil_spv_converter_s, decltype(&dxil_spv_converter_free)>
        converter_owner(converter, dxil_spv_converter_free);
    dxil_spv_converter_set_srv_remapper(converter, texture, nullptr);
    dxil_spv_converter_set_sampler_remapper(converter, sampler, nullptr);
    dxil_spv_converter_set_cbv_remapper(converter, uniform, nullptr);
    dxil_spv_converter_set_uav_remapper(converter, unsupported_uav, nullptr);
    const dxil_spv_option_physical_storage_buffer address_mode{{DXIL_SPV_OPTION_PHYSICAL_STORAGE_BUFFER},
                                                             DXIL_SPV_FALSE};
    check(dxil_spv_converter_add_option(converter, &address_mode.base), "Disable buffer device addresses");
    check(dxil_spv_converter_run(converter), "DXIL translation");
    dxil_spv_compiled_spirv module{};
    check(dxil_spv_converter_get_compiled_spirv(converter, &module), "SPIR-V retrieval");
    if (!module.data || module.size < 20 || module.size > (1u << 20) || module.size % 4)
        throw std::runtime_error("Invalid SPIR-V module size");
    std::ofstream stream(output, std::ios::binary);
    stream.write(static_cast<const char*>(module.data), static_cast<std::streamsize>(module.size));
    stream.close();
    if (!stream)
        throw std::runtime_error("Cannot write the SPIR-V module");
}
}

int main(int argc, char** argv) {
    if (argc != 3) {
        std::cerr << "Usage: riko_dxil_descriptor INPUT.dxil OUTPUT.spv\n";
        return 2;
    }
    try {
        translate(argv[1], argv[2]);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
