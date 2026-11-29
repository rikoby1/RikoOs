# Architecture

RikoOS uses a Debian Live host and a native x86-64 guest compatibility runtime. Vulkan backs the graphics prototype. Each subsystem has a synthetic test boundary.

| Component | Current prototype | Open boundary |
| --- | --- | --- |
| `os/` | UEFI boot recipe, Tk console, USB storage discovery and one-attempt Xorg startup guard | Automatic graphical session retest and physical disk-isolation checks |
| `runtime/` PE and ABI | AMD64 PE mapping, relocations, import binding, Win64 gateway, TLS and bounded unwind fixtures | Full title initialization, DLL dependencies, guest thread lifecycle and FH4 dispatch |
| `runtime/` storage | DirectStorage queue, status and file objects, bounded raw/zlib reads, cancellation and positioned host I/O | Native multi-queue event/fence completion, page-backed writes and other codecs |
| `graphics/` | Vulkan reference renderer, descriptor arrays, RDNA2 lowering and Wave64 compute feeding indirect draws | General guest command decode, shader resources, control flow and synchronization |
| `graphics/` memory | Per-GPU and per-heap accounting, small-GPU admission limits and synthetic texture eviction | Representative streaming workloads and recovery under memory pressure |
| `runtime/saves.py` | Transactional local slots, integrity checks and backup | Guest save API integration and verified physical detach recovery |
| `probe/` | Local host, Vulkan, storage and package inspection | Sanitized Linux test summaries |

The OS boots from a dedicated USB device. The game is expected on a separate external USB disk. The storage service excludes the boot disk from game selection, mounts the game volume read-only and can use an existing `RIKO_DATA` ext4 partition on that external device. Automatic internal disk discovery is disabled by the live configuration. Physical disk isolation still needs an explicit verification run.

The integrated graphics fixture queues synthetic data through the native DirectStorage bridge, translates bounded shader stages and dispatches compute before recording two indirect draws. A compute-to-indirect Vulkan barrier makes the generated arguments visible to the draws. Each graphics pipeline binds its own material descriptor set. The final image is checked against a CPU reference.

[Graphics notes](graphics/README.md) | [Import inventory](IMPORT_STATUS.md) | [Roadmap](ROADMAP.md)
