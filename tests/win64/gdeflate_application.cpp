#include <stddef.h>
#include <stdint.h>
#include "gdeflate_payload.h"

struct Guid {
    uint32_t a;
    uint16_t b, c;
    uint8_t d[8];
};

struct Codec;
struct CodecMethods {
    unsigned (*query)(Codec*, const Guid&, Codec**);
    unsigned (*add_ref)(Codec*);
    unsigned (*release)(Codec*);
    unsigned (*compress)(Codec*, const void*, size_t, unsigned, void*, size_t, size_t*);
    unsigned (*decompress)(Codec*, const void*, size_t, void*, size_t, size_t*);
    size_t (*bound)(Codec*, size_t);
};
struct Codec { const CodecMethods* methods; };

extern "C" __declspec(dllimport) unsigned DStorageCreateCompressionCodec(uint8_t, uint32_t, const Guid&, Codec**);
static const Guid iid{0x84ef5121, 0x9b43, 0x4d03, {0xb5, 0xc1, 0xcc, 0x34, 0x60, 0x6b, 0x26, 0x2d}};
static const Guid* volatile codec_iid = &iid;
static const Guid unknown{0, 0, 0, {0xc0, 0, 0, 0, 0, 0, 0, 0x46}};
static constexpr unsigned decoded_size = 2 * 65536 + 513;
static Codec *codec, *identity;
static unsigned char output[decoded_size + 1];
static size_t written;

extern "C" unsigned riko_entry() {
    constexpr unsigned not_impl = 0x80004001;
    if (DStorageCreateCompressionCodec(0, 0, *codec_iid, &codec) != not_impl || codec) return 1;
    if (DStorageCreateCompressionCodec(1, 0, *codec_iid, &codec) || !codec) return 2;
    if (codec->methods->query(codec, unknown, &identity) || identity != codec ||
        identity->methods->release(identity) != 1) return 3;
    output[0] = 13;
    output[decoded_size] = 29;
    written = 99;
    if (codec->methods->decompress(codec, compressed, sizeof(compressed), output, decoded_size - 1, &written)
            != 0x8007007a || written || output[0] != 13) return 4;
    if (codec->methods->decompress(codec, compressed, sizeof(compressed) - 1, output, sizeof(output), &written)
            != 0x8007000d || written || output[0] != 13) return 5;
    if (codec->methods->decompress(codec, compressed, sizeof(compressed), output, sizeof(output), &written) ||
        written != decoded_size || output[decoded_size] != 29) return 6;
    for (unsigned i = 0; i < decoded_size; ++i) {
        if (output[i] != static_cast<unsigned char>(i * 11 + i / 509)) return 7;
    }
    if (codec->methods->compress(codec, output, decoded_size, 0, output, sizeof(output), &written) != not_impl ||
        written || codec->methods->release(codec)) return 8;
    return 0;
}
