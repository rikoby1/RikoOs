# RikoOS Native

RikoOS Native is an experimental research prototype for a USB-bootable, Windows-independent system for studying Xbox Series S compatibility on an x86-64 PC. **GTA VI playability and physical USB boot are unverified.** Current evidence covers a synthetic Vulkan scene, selected storage behavior and offline executable inspection.

The project is independent of Rockstar Games, Microsoft and Xbox. It contains source code, synthetic fixtures and build recipes. Game executables, console binaries and assets are supplied separately for authorized local research.

## Hardware and tools

- **Target** · ASUS ROG Strix G15 G513IC, Ryzen 7 4800H, 16 GiB RAM, Radeon integrated graphics and GeForce RTX 3050 Laptop GPU with 4 GiB VRAM. These are tested development specs. Minimum gameplay requirements are unknown.
- **Live system** · x86-64 UEFI machine, separate USB boot media and a separate external USB drive for local game files. The intended layout keeps the game volume read-only.
- **Development** · Python 3.10+ and Git. The GPU test also needs a C++17 toolchain, CMake 3.20+, Vulkan 1.1, `glslc`, `spirv-val` and the Khronos validation layer. The Tk UI test needs a graphical session with Tkinter. RikoProbe optionally uses `vulkaninfo`, `nvidia-smi` and `pefile`.

## Develop from source

From the checkout root:

```sh
python -m unittest discover -s tests -v
python -m runtime.check_native_gateway -v
python -m unittest discover -s probe -v
python -m unittest discover -s os -v
python graphics/check.py
```

Run the GPU command before the OS suite to exercise the console's real GPU action. Environment-dependent tests can skip when Tk or the compiled renderer is unavailable. To inspect the host, run `python probe/rikoprobe.py --output hardware-report.json`. Keep raw reports local.

The native gateway test requires x86-64 and `rustc` with a working host linker. It compiles a synthetic fixture and runs it against the existing storage queue. Its documented host run is Windows.

## Build the Debian Live ISO

Use a disposable Debian 13 amd64 VM or a dedicated Linux builder with package mirror access, root and a Linux filesystem. In that environment, run as root:

```sh
sh os/prepare-builder.sh --install
sh os/build.sh
```

The build recipe writes an ISO and SHA-256 checksum under `os/build-*/`. Test the ISO in a UEFI VM with host disk passthrough disabled. On a physical machine, use a dedicated USB and verify the target device before writing the image. Physical boot, driver behavior and Secure Boot still need testing. [Builder comparison](os/BUILD-ENVIRONMENT.md)

## Test evidence and limitations

| Area | Result | Scope |
| --- | --- | --- |
| Runtime | 34 Python tests and 2 compiled gateway tests passed on Windows | Synthetic AMD64 PE mapping, imports, DIR64 relocation, TLS initialization, selected host calls, Scarlett storage and saves |
| Host probe | 3 tests passed | Synthetic package inventory and probe behavior. A local Windows probe also confirmed both GPUs and sampled USB I/O |
| Live-system components | 10 tests passed | Windows-hosted storage policy fixtures, Tk, PCM and controller events. Linux boot and physical devices remain open |
| Vulkan | 12,288 matching pixels per GPU, zero validation errors, 3,456 differences detected in the wrong-shader control | Synthetic textured triangle with separate texture and sampler descriptors on Radeon and RTX 3050 under Windows |

Open issues include invoking native guest entry points and TLS callbacks, lazy delay-load dispatch, the Scarlett call gateway, BCPack and page destinations, Xbox shader translation and descriptor behavior, physical Linux drivers, game audio and controls, and game save/load. There are no verified gameplay FPS figures.

RikoOS Native source is available under the [MIT License](LICENSE).

[Architecture](ARCHITECTURE.md) · [Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [Licenses and provenance](LICENSES.md) · [Publishing source updates](RELEASING.md)
