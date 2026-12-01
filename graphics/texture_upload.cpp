#include "addrlib_navi21.h"

#include <cstring>

extern "C"
#if defined(_WIN32)
__declspec(dllexport)
#endif
int riko_detile_rgba8(const char* input, size_t input_size, char* output, size_t output_size,
                     unsigned width, unsigned height) noexcept {
    constexpr size_t limit = 32u << 20;
    if (!input || !output || !width || width > 2048 || !height || height > 2048 ||
        input_size > limit || output_size != size_t(width) * height * 4)
        return 1;
    try {
        riko_addr::Navi21 gpu;
        ADDR2_COMPUTE_SURFACE_INFO_INPUT surface{sizeof(surface)};
        surface.flags.texture = 1;
        surface.swizzleMode = ADDR_SW_64KB_S;
        surface.resourceType = ADDR_RSRC_TEX_2D;
        surface.format = ADDR_FMT_8_8_8_8;
        surface.width = width;
        surface.height = height;
        surface.numSlices = surface.numMipLevels = surface.numSamples = surface.numFrags = 1;
        ADDR2_COMPUTE_SURFACE_INFO_OUTPUT layout{sizeof(layout)};
        if (Addr2ComputeSurfaceInfo(gpu.output.hLib, &surface, &layout) != ADDR_OK || layout.surfSize != input_size)
            return 1;
        ADDR2_COMPUTE_SURFACE_ADDRFROMCOORD_INPUT coord{sizeof(coord)};
        coord.swizzleMode = surface.swizzleMode;
        coord.flags = surface.flags;
        coord.resourceType = surface.resourceType;
        coord.bpp = 32;
        coord.unalignedWidth = width;
        coord.unalignedHeight = height;
        coord.numSlices = coord.numMipLevels = coord.numSamples = coord.numFrags = 1;
        for (coord.y = 0; coord.y < height; ++coord.y) {
            for (coord.x = 0; coord.x < width; ++coord.x) {
                ADDR2_COMPUTE_SURFACE_ADDRFROMCOORD_OUTPUT address{sizeof(address)};
                if (Addr2ComputeSurfaceAddrFromCoord(gpu.output.hLib, &coord, &address) != ADDR_OK ||
                    address.bitPosition || address.addr > input_size - 4)
                    return 1;
                std::memcpy(output + 4 * (size_t(coord.y) * width + coord.x), input + address.addr, 4);
            }
        }
        return 0;
    } catch (...) {
        return 1;
    }
}
