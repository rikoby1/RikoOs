# Architecture

| Component | Implemented | Next boundary |
| --- | --- | --- |
| `os/` | Debian Live build recipe, UEFI GRUB configuration, Tk console and USB volume service | UEFI VM boot, then physical AMD/NVIDIA Linux testing |
| `runtime/pe_image.py`, `guest.py`, `import_inventory.py` | PE32+ section mapping into bounded, non-executable bytearrays. Named and ordinal imports, RVA delay descriptors, DIR64 relocations, TLS metadata, explicit IAT binding and import grouping | Running an entry point from a mapped PE, lazy delay-load dispatch and thread TLS |
| `runtime/native_gateway.rs` | Compiled x64 fixture drives ordered TLS process-attach callbacks and an indirect Win64 import into the synthetic DirectStorage dispatch | Linux Win64 to SysV verification and COM-style queue objects |
| `runtime/scarlett_storage.py` and `stream.py` | 72-byte request decoding, serialized submit, completion markers and bounded raw/zlib reads into flat buffers | Guest call table, page-backed writes, further codecs |
| `graphics/` | Vulkan textured reference scene, SPIR-V validation, per-heap allocation checks and staged-copy tests | Console resource descriptors, shader translation and representative scenes |
| `runtime/saves.py` | Transactional SQLite slots, revisions, integrity checks and backup | Binding to the title save API and physical detach testing |
| `probe/` | Host, Vulkan, storage and local package metadata collection | Linux hardware and USB validation |

The intended disk topology uses one USB device for the boot image and a second USB device for the game. The storage service excludes the boot disk, selects game volumes over USB and mounts them read-only. It recognizes a separate, existing `RIKO_DATA` ext4 partition on the same external disk for writable data. The Linux recipe disables automatic internal disk discovery paths by configuration. Actual behavior still needs physical verification.

The compatibility layer uses host APIs behind explicit guest contracts. Unknown operations return errors. Graphics tests compare actual output against a CPU reference, with validation and a negative control. GPU memory is tracked per physical device and heap. Any multi-GPU optimization needs equivalent output and measured transfer costs.
