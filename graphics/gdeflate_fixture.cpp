#include <GDeflate.h>

#include <fstream>
#include <vector>

int main(int argc, char** argv) {
    if (argc != 2)
        return 2;
    std::vector<uint8_t> original(2 * 65536 + 513);
    for (size_t index = 0; index < original.size(); ++index)
        original[index] = static_cast<uint8_t>(index * 11 + index / 509);
    size_t size = GDeflate::CompressBound(original.size());
    std::vector<uint8_t> compressed(size);
    if (!GDeflate::Compress(compressed.data(), &size, original.data(), original.size(),
                            6, GDeflate::COMPRESS_SINGLE_THREAD))
        return 1;
    std::ofstream output(argv[1], std::ios::binary);
    output.write(reinterpret_cast<const char*>(compressed.data()), static_cast<std::streamsize>(size));
    output.close();
    return output ? 0 : 1;
}
