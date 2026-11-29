cmake_minimum_required(VERSION 3.20)
project(rikogpu LANGUAGES CXX)
find_package(Vulkan REQUIRED)
find_program(GLSLC glslc HINTS "$ENV{VULKAN_SDK}/Bin" REQUIRED)
find_program(SPIRV_VAL spirv-val HINTS "$ENV{VULKAN_SDK}/Bin" REQUIRED)
foreach(stage vert frag)
    set(src "${CMAKE_CURRENT_SOURCE_DIR}/scene.${stage}")
    set(spv "${CMAKE_CURRENT_BINARY_DIR}/scene.${stage}.spv")
    add_custom_command(OUTPUT "${spv}" COMMAND "${GLSLC}" --target-env=vulkan1.1 "${src}" -o "${spv}" DEPENDS "${src}" VERBATIM)
    list(APPEND modules "${spv}")
endforeach()
set(negative_dir "${CMAKE_CURRENT_BINARY_DIR}/negative")
set(negative_frag "${negative_dir}/scene.frag.spv")
add_custom_command(OUTPUT "${negative_frag}" "${negative_dir}/scene.vert.spv"
    COMMAND "${CMAKE_COMMAND}" -E make_directory "${negative_dir}"
    COMMAND "${CMAKE_COMMAND}" -E copy "${CMAKE_CURRENT_BINARY_DIR}/scene.vert.spv" "${negative_dir}/scene.vert.spv"
    COMMAND "${GLSLC}" --target-env=vulkan1.1 "${CMAKE_CURRENT_SOURCE_DIR}/wrong.frag" -o "${negative_frag}"
    DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/wrong.frag" "${CMAKE_CURRENT_BINARY_DIR}/scene.vert.spv" VERBATIM)
list(APPEND modules "${negative_frag}")
set(wave_source "${CMAKE_CURRENT_SOURCE_DIR}/wave64_probe.comp")
set(wave_module "${CMAKE_CURRENT_BINARY_DIR}/wave64_probe.comp.spv")
add_custom_command(OUTPUT "${wave_module}"
    COMMAND "${GLSLC}" --target-env=vulkan1.1 "${wave_source}" -o "${wave_module}"
    DEPENDS "${wave_source}" "${CMAKE_CURRENT_SOURCE_DIR}/wave64.glsl" VERBATIM)
list(APPEND modules "${wave_module}")
set(mesh_src "${CMAKE_CURRENT_SOURCE_DIR}/scene.mesh")
set(mesh_module "${CMAKE_CURRENT_BINARY_DIR}/scene.mesh.spv")
add_custom_command(OUTPUT "${mesh_module}"
    COMMAND "${GLSLC}" --target-env=vulkan1.2 "${mesh_src}" -o "${mesh_module}"
    DEPENDS "${mesh_src}" VERBATIM)
list(APPEND modules "${mesh_module}")
add_custom_target(validate_shaders ALL DEPENDS ${modules}
    COMMAND "${SPIRV_VAL}" --target-env vulkan1.1 "${CMAKE_CURRENT_BINARY_DIR}/scene.vert.spv"
    COMMAND "${SPIRV_VAL}" --target-env vulkan1.1 "${CMAKE_CURRENT_BINARY_DIR}/scene.frag.spv"
    COMMAND "${SPIRV_VAL}" --target-env vulkan1.1 "${negative_frag}"
    COMMAND "${SPIRV_VAL}" --target-env vulkan1.1 "${wave_module}"
    COMMAND "${SPIRV_VAL}" --target-env vulkan1.2 "${mesh_module}" VERBATIM)
add_executable(rikogpu raster.cpp)
add_dependencies(rikogpu validate_shaders)
target_link_libraries(rikogpu PRIVATE Vulkan::Vulkan)
target_compile_features(rikogpu PRIVATE cxx_std_17)
