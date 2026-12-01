#include "../../runtime/riko_app.h"

static constexpr unsigned width = 64;
static constexpr unsigned height = 32;
static unsigned char pixels[width * height * 4] = {0x85};
static auto* volatile destination = pixels; // Keep a DIR64 relocation.
static const char path[] = "D:\\picture.bin";
static const char traversal[] = "D:\\..\\picture.bin";

extern "C" unsigned riko_entry() {
    const auto ptr = reinterpret_cast<unsigned long long>(destination);
    if (RikoAppCall(99, 0, 0, 0, 0) != 0x80004001) return 10;
    if (RikoAppCall(RIKO_OPEN_ASSET, reinterpret_cast<unsigned long long>(traversal), sizeof(traversal) - 1, 0, 0)
            != 0x80070057) return 11;
    const auto file = RikoAppCall(RIKO_OPEN_ASSET, reinterpret_cast<unsigned long long>(path), sizeof(path) - 1, 0, 0);
    if (!file || file >= 0x80000000) return 12;
    if (RikoAppCall(RIKO_READ_ASSET, file, 4, reinterpret_cast<unsigned long long>(path), 1) != 0x80070057)
        return 13;
    if (RikoAppCall(RIKO_READ_ASSET, file, 4, ptr, sizeof(pixels)) || RikoAppCall(RIKO_CLOSE_ASSET, file, 0, 0, 0))
        return 14;
    if (pixels[0] != 17 || pixels[sizeof(pixels) - 4] != 80
                        || pixels[sizeof(pixels) - 3] != 68 || pixels[sizeof(pixels) - 2] != 96)
        return 15;
    const auto image = RikoAppCall(RIKO_CREATE_RGBA, ptr, width, height, 0);
    if (!image || image >= 0x80000000) return 16;
    if (RikoAppCall(RIKO_PRESENT_RGBA, image, 0, 0, 0) || RikoAppCall(RIKO_RELEASE_RGBA, image, 0, 0, 0)) return 17;
    if (RikoAppCall(RIKO_PRESENT_RGBA, image, 0, 0, 0) != 0x80070057) return 18;
    return 0;
}
