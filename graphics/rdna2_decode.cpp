#include <amdisa/isa_decoder.h>

#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <vector>

int main(int argc, char** argv) {
    if (argc != 3) {
        std::cerr << "Usage: riko_rdna2_decode RDNA2.xml SHADER.bin\n";
        return 2;
    }
    std::error_code issue;
    const auto size = std::filesystem::file_size(argv[2], issue);
    if (issue || !size || size > 65536 || size % sizeof(uint32_t)) {
        std::cerr << "Invalid RDNA2 instruction stream size\n";
        return 1;
    }
    std::vector<uint32_t> words(size / sizeof(uint32_t));
    std::ifstream stream(argv[2], std::ios::binary);
    if (!stream.read(reinterpret_cast<char*>(words.data()), static_cast<std::streamsize>(size))) {
        std::cerr << "Cannot read the RDNA2 instruction stream\n";
        return 1;
    }
    amdisa::IsaDecoder decoder;
    std::string error;
    std::vector<amdisa::InstructionInfoBundle> instructions;
    if (!decoder.Initialize(argv[1], error) || !decoder.DecodeInstructionStream(words, instructions, error)) {
        std::cerr << error << '\n';
        return 1;
    }
    for (const auto& bundle : instructions) {
        for (const auto& instruction : bundle.bundle)
            std::cout << instruction.instruction_name << '\t' << instruction.encoding_name << '\n';
    }
}
