# License and provenance

RikoOS Native's original source and documentation are licensed under the [MIT License](LICENSE). External tools and libraries retain their upstream terms. The source publication uses installed dependencies and references the Scarlett request layout without incorporating upstream Rust source.

## External components and references

| Component | Relationship and license reference |
| --- | --- |
| Vulkan headers and loader | SDK or Debian dependency, installed separately. [Headers notices](https://github.com/KhronosGroup/Vulkan-Headers/blob/main/LICENSE.md) · [Loader license](https://github.com/KhronosGroup/Vulkan-Loader/blob/main/LICENSE.txt) |
| shaderc and SPIRV-Tools | Build tools, installed separately. Apache-2.0 upstream. [shaderc](https://raw.githubusercontent.com/google/shaderc/main/LICENSE) · [SPIRV-Tools](https://raw.githubusercontent.com/KhronosGroup/SPIRV-Tools/main/LICENSE) |
| Python and SQLite | Host runtime and save database. [Python license](https://docs.python.org/3/license.html) · [SQLite public-domain dedication](https://www.sqlite.org/copyright.html) |
| Debian live-build and image packages | External packages selected by the recipe. live-build uses GPL-3.0-or-later. An image distribution needs a separate package inventory and review of notices, source obligations and firmware redistribution terms. [Debian live-build copyright](https://sources.debian.org/src/live-build/1%3A20250505%2Bdeb13u1/debian/copyright) |
| VIctory and Snre | Technical references for the observed request layout and slot behavior in the Scarlett storage prototype. Local Snre source is GPL-3.0-or-later. This snapshot contains a Python implementation of the observed layout and does not bundle the upstream Rust implementation. [Snre upstream](https://github.com/snre-fluar/VIctory-RTX3050-laptop) |
| Shader formats and opcodes | XCL (GPL-2.0-only) technical notes informed observed container field positions. The implementation and synthetic fixtures are original. No XCL source, upstream fixtures, or game shaders are distributed. [LLVM DXContainer](https://llvm.org/docs/DirectX/DXContainer.html) · [AMD RDNA 2 ISA](https://www.amd.com/content/dam/amd/en/documents/radeon-tech-docs/instruction-set-architectures/rdna2-shader-instruction-set-architecture.pdf) |

The source review found no vendored dependency trees or third-party binary payloads. References and package names do not grant ownership over external code, games, console system files or trademarks.

The local XCL revision `b49be183` (GPL-2.0-only) served as an ABI reference for the argument shapes of default CPU allocation and logical physical-page XMem calls. The RikoOS implementation uses its own bounded allocator and contains no XCL implementation code.

The local VIctory-NVIDIA revision `d12eb1b` (GPL-3.0-or-later) served as a technical reference for provider resolution and Windows loader ordering. RikoOS distributes its original implementation.

The published VIctory-NVIDIA v2026.11.29.01 notes informed comparisons of pipeline and descriptor lifetime. The victory-linux-nvidia v0.1.3 prerelease (`d909837`, GPL-3.0-or-later) and public README informed comparisons of Wave64 synchronization, scratch reuse and descriptor retirement. RikoOS uses its own Vulkan implementation and synthetic fixtures. [VIctory-NVIDIA release](https://github.com/trustno1-coder/VIctory-NVIDIA/releases/tag/v2026.11.29.01) | [victory-linux-nvidia prerelease](https://github.com/dfmbrollins/victory-linux-nvidia/releases/tag/v0.1.3)

The Win64 integer conversion implementation follows Microsoft's documented CRT contract. Its synthetic fixture compares the prototype with a separately installed Windows UCRT. [Microsoft CRT numeric conversion](https://learn.microsoft.com/en-us/cpp/c-runtime-library/string-to-numeric-value-functions)
