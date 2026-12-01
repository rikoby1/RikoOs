#include <libdeflate.h>

#include <cstdint>
#include <memory>

namespace {
constexpr size_t tile_size = 65536;
constexpr size_t limit = 32u << 20;

uint32_t word(const uint8_t* bytes) {
    return uint32_t(bytes[0]) | uint32_t(bytes[1]) << 8 |
           uint32_t(bytes[2]) << 16 | uint32_t(bytes[3]) << 24;
}
}

extern "C"
#if defined(_WIN32)
__declspec(dllexport)
#endif
int riko_gdeflate_decode(const uint8_t* input, size_t stored, uint8_t* output, size_t decoded) {
    if (!input || !output || stored < 12 || stored > limit || !decoded || decoded > limit ||
        input[0] != 4 || input[1] != 251)
        return 1;
    const size_t tiles = word(input) >> 16;
    const auto options = word(input + 4);
    const size_t tail = options >> 2;
    if (!tiles || tiles > (stored - 8) / 4 || (options & 3) != 1 || tail >= tile_size ||
        (tiles - 1) * tile_size + (tail ? tail : tile_size) != decoded)
        return 1;
    const auto* table = input + 8;
    const auto* data = table + tiles * 4;
    const size_t data_size = stored - static_cast<size_t>(data - input);
    size_t start = 0;
    for (size_t tile = 1; tile < tiles; ++tile) {
        const size_t end = word(table + tile * 4);
        if (end <= start || end >= data_size)
            return 1;
        start = end;
    }
    if (!data_size || data_size - start != word(table))
        return 1;

    std::unique_ptr<libdeflate_gdeflate_decompressor, decltype(&libdeflate_free_gdeflate_decompressor)>
        decoder(libdeflate_alloc_gdeflate_decompressor(), libdeflate_free_gdeflate_decompressor);
    if (!decoder)
        return 2;
    start = 0;
    for (size_t tile = 0; tile < tiles; ++tile) {
        const size_t end = tile + 1 == tiles ? data_size : word(table + (tile + 1) * 4);
        const size_t count = tile + 1 == tiles && tail ? tail : tile_size;
        libdeflate_gdeflate_in_page page{data + start, end - start};
        size_t actual{};
        if (libdeflate_gdeflate_decompress(decoder.get(), &page, 1, output + tile * tile_size, count, &actual)
            != LIBDEFLATE_SUCCESS || actual != count)
            return 1;
        start = end;
    }
    return 0;
}
