#pragma once
#include <addrinterface.h>
#include <cstdlib>
#include <stdexcept>
#include <string>

namespace riko_addr {
inline void* ADDR_API allocate(const ADDR_ALLOCSYSMEM_INPUT* request) { return std::malloc(request->sizeInBytes); }
inline ADDR_E_RETURNCODE ADDR_API release(const ADDR_FREESYSMEM_INPUT* request) {
    std::free(request->pVirtAddr);
    return ADDR_OK;
}

inline void check(ADDR_E_RETURNCODE code) {
    if (code != ADDR_OK)
        throw std::runtime_error("AMD addrlib error " + std::to_string(code));
}

struct Navi21 {
    ADDR_CREATE_OUTPUT output{sizeof(output)};
    Navi21() {
        ADDR_CREATE_INPUT input{sizeof(input)};
        input.chipEngine = 0x0d;  // Arctic Islands and later
        input.chipFamily = 0x8f;  // Navi
        input.chipRevision = 0x28;  // Navi21
        input.callbacks = {allocate, release, nullptr};
        input.createFlags.fillSizeFields = 1;
        check(AddrCreate(&input, &output));
    }
    Navi21(const Navi21&) = delete;
    Navi21& operator=(const Navi21&) = delete;
    ~Navi21() { AddrDestroy(output.hLib); }
};
}
