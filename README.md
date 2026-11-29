# RikoOS Native

RikoOS Native is an experimental Linux and Vulkan compatibility project for Xbox Series X|S software on x86-64 PCs. Its long-term goal is accurate, stable local Grand Theft Auto VI story-mode gameplay from a dedicated USB live system, using a native runtime without Windows, Wine or Proton. **Actual GTA VI gameplay has not been verified.** There is no verified in-game frame, FPS, input, audio or save/load result.

This independent project distributes source code, build recipes and synthetic fixtures. It is unaffiliated with Rockstar Games, Microsoft or Xbox.

## What has been tested

| Environment | Result | Scope |
| --- | --- | --- |
| Physical USB boot on ASUS ROG Strix G15 G513IC | An operator booted Debian 13 Live and reached automatic login. The RikoOS graphical console opened through a manual Xorg session on tty2 after automatic Xorg repeatedly restarted on tty1. | A one-attempt-per-boot guard has synthetic coverage. The initial Xorg exit cause and a physical retest of the guard remain open. |
| Same physical Linux session | The console automatically detected the external USB SSD and located the local GTA VI directory. AMD RADV and NVIDIA RTX 3050 Laptop NVK were usable. The Vulkan reference test exited 0 with zero validation errors. Idle RAM was about 900 MiB. | These operator-reported results cover the console, storage discovery and a synthetic Vulkan probe. The launch screen reported the missing Scarlett runtime. |
| Windows AMD64, Radeon and RTX 3050 Laptop GPU | The integrated DirectStorage, RDNA2 and Vulkan test matched 12,288 pixels per GPU with zero validation errors. Each of two wrong-lane controls changed 3,456 pixels on NVIDIA. | Synthetic storage loads shader and draw records. A Wave64 compute stage reads both halves and writes the indirect buffer for two pipelines with separate descriptors. This integrated checkpoint still needs Linux verification. |

The Windows source publication check passed 105 Python, 45 native gateway, three probe and 11 live-system tests. Six tests were skipped across those suites.

The static inventory contains **587 direct import records** and **599 records across seven adjacent DLLs**. It found **326 direct static candidates** (120 native names and 206 adjacent exports), one partial storage provider and **260 unresolved direct records**. The adjacent DLL chain has **275 unresolved records**. Static name or ordinal matches are tracked separately from independently tested behavior and title-level behavior. [Import inventory](IMPORT_STATUS.md)

## Develop and test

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
