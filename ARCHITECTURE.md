# Architecture

| Component | Implemented | Next boundary |
| --- | --- | --- |
| `os/` | Debian Live build recipe, UEFI GRUB configuration, Tk console and USB volume service | UEFI VM boot, then physical AMD/NVIDIA Linux testing |
| `runtime/pe_image.py`, `guest.py`, `import_inventory.py` | PE32+ section mapping into bounded, non-executable bytearrays. Named and ordinal imports, RVA delay descriptors, DIR64 relocations, TLS metadata, explicit IAT binding and import grouping | Running an entry point from a mapped PE, lazy delay-load dispatch and thread TLS |
| `runtime/native_gateway.rs`, `native_image.py`, `native_storage.rs`, `native_win32.rs`, `native_files.rs`, `native_thread.rs` | Compiled x64 ABI probe, sealed synthetic PE pages, ordered TLS callbacks, named Win32 thunks, an OS-managed worker stack, scoped TLS and virtual reservations, and typed storage vtables | Linux validation of the current tests, exception dispatch and verified title-facing COM interfaces |
| `runtime/startup_check.py`, `native_crt.rs`, `native_unwind.rs` | Read-only startup preflight, adjacent DLL export resolution, scoped CRT, and AMD64 function-table and stack reconstruction | Complete title import binding and Windows context capture, unwinding and exception delivery |
| `runtime/scarlett_storage.py`, `stream.py`, `pages.py`, `xmem.py` | Bounded raw/zlib reads into flat buffers or checked 64 KiB pages, binding destination pages at enqueue, lazy physical reservations and a resident memory cap | Title xmem mapping, asynchronous requests and further codecs |
| `runtime/asset_files.py`, `file_calls.py` | Confined read-only handles and selected synchronous Win32 asset calls through the synthetic guest import table, with separate input and output section permissions | Runtime file-object integration and game startup |
| `graphics/` | Vulkan texture and sampler descriptors, per-heap allocation checks, known Xbox shader containers, a synthetic RDNA2 probe with scalar compares and forward SCC control flow, and bounded RTS0 descriptor-table resolution | Wave behavior, shader input and output mapping, Scarlett descriptor translation and representative scenes |
| `runtime/saves.py` | Transactional SQLite slots, revisions, integrity checks and backup | Binding to the title save API and physical detach testing |
| `probe/` | Host, Vulkan, storage and local package metadata collection | Linux hardware and USB validation |

The intended disk topology uses one USB device for the boot image and a second USB device for the game. The storage service excludes the boot disk, selects game volumes over USB and mounts them read-only. It recognizes a separate, existing `RIKO_DATA` ext4 partition on the same external disk for writable data. The Linux recipe disables automatic internal disk discovery paths by configuration. Actual behavior still needs physical verification.

The compatibility layer uses host APIs behind explicit guest contracts. Unknown operations return errors. Graphics tests compare actual output against a CPU reference, with validation and a negative control. Live and peak Vulkan allocations are tracked per physical device and heap. Allocation checks use physical heap capacity and the driver budget when available. Any multi-GPU optimization needs equivalent output and measured transfer costs.
