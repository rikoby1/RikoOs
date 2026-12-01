#include "addrlib_navi21.h"

#include <array>
#include <charconv>
#include <iostream>
#include <stdexcept>
#include <string_view>

namespace {
unsigned number(std::string_view text, unsigned max) {
    unsigned result{};
    const auto parse = std::from_chars(text.data(), text.data() + text.size(), result);
    if (parse.ec != std::errc{} || parse.ptr != text.data() + text.size() || !result || result > max)
        throw std::runtime_error("Surface dimension, slice count or mip count is out of range");
    return result;
}
}

int main(int argc, char** argv) {
    if (argc != 7) {
        std::cerr << "Usage: riko_texture_layout rgba8|bc1 linear|64k WIDTH HEIGHT SLICES MIPS\n";
        return 2;
    }
    try {
        const std::string_view format(argv[1]), mode(argv[2]);
        if ((format != "rgba8" && format != "bc1") || (mode != "linear" && mode != "64k"))
            throw std::runtime_error("Unsupported texture format or swizzle");
        riko_addr::Navi21 gpu;
        ADDR2_COMPUTE_SURFACE_INFO_INPUT input{sizeof(input)};
        input.flags.texture = 1;
        input.swizzleMode = mode == "linear" ? ADDR_SW_LINEAR : ADDR_SW_64KB_S;
        input.resourceType = ADDR_RSRC_TEX_2D;
        input.format = format == "rgba8" ? ADDR_FMT_8_8_8_8 : ADDR_FMT_BC1;
        input.width = number(argv[3], 16384);
        input.height = number(argv[4], 16384);
        input.numSlices = number(argv[5], 2048);
        input.numMipLevels = number(argv[6], 15);
        const unsigned largest = input.width > input.height ? input.width : input.height;
        if ((largest >> (input.numMipLevels - 1)) == 0)
            throw std::runtime_error("Mip count exceeds the surface dimensions");
        input.numSamples = input.numFrags = 1;
        std::array<ADDR2_MIP_INFO, 15> mips{};
        ADDR2_COMPUTE_SURFACE_INFO_OUTPUT layout{sizeof(layout)};
        layout.pMipInfo = mips.data();
        riko_addr::check(Addr2ComputeSurfaceInfo(gpu.output.hLib, &input, &layout));
        std::cout << layout.surfSize << '\t' << layout.sliceSize << '\t' << layout.baseAlign << '\n';
        for (unsigned index = 0; index < input.numMipLevels; ++index)
            std::cout << index << '\t' << mips[index].pitch << '\t' << mips[index].height << '\t'
                      << mips[index].offset << '\t' << mips[index].macroBlockOffset << '\t'
                      << mips[index].mipTailOffset << '\n';
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
