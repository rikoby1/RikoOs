# RikoOS Native

Development is paused. This checkpoint preserves the source, test fixtures and known gaps for a later restart. [Project status](PROJECT_STATE.md)

RikoOS Native is an experimental Linux and Vulkan compatibility project for Xbox Series X|S software on x86-64 PCs. Its long-term goal is accurate, stable local Grand Theft Auto VI story-mode gameplay from a dedicated USB live system, using a native runtime without Windows, Wine or Proton. **Actual GTA VI gameplay has not been verified.** There is no verified in-game frame, FPS, input, audio or save/load result.

This independent project distributes source code, build recipes and synthetic fixtures. It is unaffiliated with Rockstar Games, Microsoft or Xbox.

## What has been tested

| Environment | Result | Scope |
| --- | --- | --- |
| Physical USB boot on ASUS ROG Strix G15 G513IC | An operator booted Debian 13 Live and reached automatic login. The RikoOS graphical console opened through a manual Xorg session on tty2 after automatic Xorg repeatedly restarted on tty1. | A one-attempt-per-boot guard has synthetic coverage. The initial Xorg exit cause and a physical retest of the guard remain open. |
| Same physical Linux session | The console automatically detected the external USB SSD and located the local GTA VI directory. AMD RADV and NVIDIA RTX 3050 Laptop NVK were usable. The Vulkan reference test exited 0 with zero validation errors. Idle RAM was about 900 MiB. | These operator-reported results cover the console, storage discovery and a synthetic Vulkan probe. The launch screen reported the missing Scarlett runtime. |
| Windows AMD64, Radeon and RTX 3050 Laptop GPU | The integrated DirectStorage, RDNA2 and Vulkan test matched 12,288 pixels per GPU with zero validation errors. Each of two wrong-lane controls changed 3,456 pixels on NVIDIA. | Synthetic storage loads shader and draw records. A Wave64 compute stage reads both halves and writes the indirect buffer for two pipelines with separate descriptors. This integrated checkpoint still needs Linux verification. |

The Windows shutdown check passed 119 Python, 61 native gateway, three probe and 13 live-system tests. Four platform-specific cases were skipped. The DirectStorage, RDNA2 and Vulkan integration passed on Radeon and RTX 3050 with zero validation errors. An independent Win64 Scarlett client returned zero on RTX 3050 after creating the scoped base 2.4 device and testing two root-signature versions. The latest changes still need Debian verification. Earlier operator reports cover WSL with llvmpipe and the physical USB checks above.

The latest recorded static inventory contains **587 direct import records** and **599 records across seven adjacent DLLs**. It counts **240 direct and 246 adjacent records without a provider**, or **242 direct and 247 adjacent compatibility gaps** when limited Scarlett graphics providers are included. The P0 startup group accounts for 14 direct and 51 adjacent gaps. Static matches, independent application tests and title-level evidence have separate statuses. [Import inventory](IMPORT_STATUS.md)

The scoped PE launcher supports trusted test applications with a declared dependency graph, startup checks, owned DLL and CRT/TLS state, and optional storage and graphics services. Desktop D3D12/DXGI fixtures cover resource and command submission, fence events and Vulkan presentation. The Scarlett base-device path lacks the console GPU virtual address contract and command ABI. General SEH/FH4 continuation, the title's graphics and media pipeline, and actual gameplay remain open.

## Develop and test

See [RESTORE.md](RESTORE.md) for a clean checkout, Debian and Windows setup commands, and pinned optional library revisions.

The project targets a Ryzen 7 4800H, 16 GiB RAM, Radeon integrated graphics and an RTX 3050 Laptop GPU with 4 GiB VRAM. Minimum gameplay requirements are unknown. Native tests use an x86-64 Linux or Windows host with Python 3.10+ and Rust 1.85 or newer. Graphics tests also require CMake 3.20+, a C++17 compiler, Vulkan 1.1 headers, loader and driver, `glslc`, `spirv-val` and the Khronos validation layer. The root-signature probe additionally requires `dxc`.

Run from the repository root. These tests use project fixtures and require no game files.

```sh
python -m unittest discover -s tests -v
python -m runtime.check_native_gateway -v
python -m unittest discover -s probe -v
python graphics/check.py
python -m graphics.check_integration
python -m graphics.check_wave64
python -m graphics.check_descriptors
```

Use `python3` on systems without a `python` alias. Run `python -m unittest discover -s os -v` for the live-system fixtures. Tk tests need Tkinter and a graphical session, and boot tests need a POSIX shell. A skip is recorded separately from a pass. Keep generated reports local.

The Debian Live recipe assumes an x86-64 Debian 13 builder, preferably a VM without host disk passthrough. Use separate USB boot media and external USB storage for physical tests. Check the selected device before writing any image. Secure Boot has not been verified. [Live-system build guide](os/README.md) | [Builder requirements](os/BUILD-ENVIRONMENT.md)

## Contribute

The roadmap lists scoped tasks with testable outcomes. RikoOS Native's original source and documentation are available under the MIT License. Keep source references and required third-party notices in the provenance record. [Contribution guide](CONTRIBUTING.md) | [Roadmap](ROADMAP.md) | [Architecture](ARCHITECTURE.md) | [License and provenance](LICENSES.md)
