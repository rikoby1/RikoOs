#ifndef RIKO_APP_H
#define RIKO_APP_H

/* Win64 application ABI. Handles are positive and below 0x80000000.
   Operations without a handle result return zero. Failures return an HRESULT. */
enum RikoAppOperation {
    RIKO_OPEN_ASSET = 1,   /* UTF-8 guest path address, byte length, 0, 0 */
    RIKO_READ_ASSET,       /* file handle, file offset, writable guest address, byte length */
    RIKO_CLOSE_ASSET,      /* file handle, 0, 0, 0 */
    RIKO_CREATE_RGBA,      /* guest pixel address, width, height, 0 */
    RIKO_PRESENT_RGBA,     /* texture handle, 0, 0, 0 */
    RIKO_RELEASE_RGBA,     /* texture handle, 0, 0, 0 */
    RIKO_PRESENT_D3D12_RGBA, /* ID3D12Resource*, width, height, byte offset */
};

#ifdef __cplusplus
extern "C"
#endif
__declspec(dllimport) unsigned long long RikoAppCall(unsigned operation, unsigned long long a,
    unsigned long long b, unsigned long long c, unsigned long long d);

#endif
