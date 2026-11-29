# Development roadmap

RikoOS has booted from a physical USB and rendered synthetic Vulkan scenes. Current work targets the gaps between those results and verified native Linux title gameplay. [Test evidence](README.md#what-has-been-tested)

| Priority | Contribution task | Acceptance check |
| --- | --- | --- |
| Start here | Re-run the gateway and integrated graphics suites on physical Linux with RADV and NVK. | Record driver versions, actual passes and skips, Vulkan validation output and pixel counts. Submit a sanitized summary. |
| Start here | Add a documented Win32 or CRT provider from the import inventory, such as a bounded file or standard I/O operation. | Cover Win64 argument layout, return values and error behavior through a mapped synthetic PE. Update the static inventory and behavior evidence separately. |
| Runtime | Extend multi-module GS/TLS, FD and handle ownership, and SEH/FH4 dispatch. | Exercise two independent synthetic DLLs across thread attach and detach. Test handler search, unwind, context restoration and rejection of invalid guest state in an isolated process. |
| Storage | Add native DirectStorage fence and event completion across concurrent queues. | Prove completion and error ordering with deterministic parallel reads, cancellation and teardown. Develop page-target writes and additional codecs as separate cases. |
| Graphics | Extend RDNA2 lowering for vertex, pixel and mesh stages, including resource access and control flow. | Add redistributable opcode fixtures and a reference output. Check SPIR-V validation and equivalent Vulkan output on available AMD and NVIDIA hardware. Report unsupported features. |
| Graphics | Extend descriptor lifetime tracking and command recording beyond the two-draw fixture. | Rebind a resource while an earlier submission is in flight. Verify both outputs, fence-gated retirement and zero synchronization validation errors. |
| Memory | Exercise texture residency under a 4 GiB device budget. | Force eviction with a synthetic texture stream. Compare output before and after reload and verify allocations and fences return to the expected state. |
| Live system | Investigate the first Xorg exit and verify the existing retry guard on physical hardware. | Capture sanitized Xorg and getty diagnostics. Verify one automatic attempt per boot, manual fallback, SSD discovery and internal disk isolation. |
| Title integration | Verify startup, rendering, controls, audio, streaming and save/load with authorized local assets. | Keep title inputs local. Record reproducible evidence for each milestone and measure actual frame times only after a stable, correctly rendered scene. |

[Import inventory](IMPORT_STATUS.md) | [Architecture](ARCHITECTURE.md) | [Contribution guide](CONTRIBUTING.md)
