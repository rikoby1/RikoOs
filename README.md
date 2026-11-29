# RikoOS Native

RikoOS Native is an experimental research prototype for a USB-bootable, Windows-independent system for studying Xbox Series S compatibility on an x86-64 PC. **GTA VI playability is unverified.** The project owner reported that the first ISO booted from USB through the Debian login prompt on the target laptop. The corrected login and graphical session await a physical retest. Current evidence covers a synthetic Vulkan scene, selected storage behavior and offline executable inspection.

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
python -m graphics.check_rdna2
```

Run the GPU command before the OS suite to exercise the console's real GPU action. Environment-dependent tests can skip when Tk or the compiled renderer is unavailable. To inspect the host, run `python probe/rikoprobe.py --output hardware-report.json`. Keep raw reports local.

The native gateway test requires x86-64 and `rustc` with a working host linker. It runs an original mapped PE, a Win64/SysV argument probe, and Scarlett-style storage vtables. Its recorded host run is Windows. The Debian build recipe runs the same suite before image creation.

From a Debian WSL2 terminal, `bash os/wsl-build.sh --check` runs the native and Python checks on the distro filesystem. Use `--iso` to attempt a Live image with the installed build prerequisites. Logs and any verified ISO are written under `.build/linux/` in the source checkout.

With `dxc` on PATH, run `python -m graphics.check_descriptors` to compile and inspect synthetic D3D12 1.0 and 1.1 root signatures.

## Build the Debian Live ISO

Use a disposable Debian 13 amd64 VM or a dedicated Linux builder with package mirror access, root and a Linux filesystem. In that environment, run as root:

```sh
sh os/prepare-builder.sh --install
sh os/build.sh
```

The build recipe writes an ISO and SHA-256 checksum under `os/build-*/`. Test the ISO in a UEFI VM with host disk passthrough disabled. On a physical machine, use a dedicated USB and verify the target device before writing the image. The first physical boot reached tty1 and exposed an automatic-login failure. The revised recipe includes Debian's user-setup helper and keeps the text shell available if Xorg fails. [Builder comparison](os/BUILD-ENVIRONMENT.md)

## Test evidence and limitations

| Area | Result | Scope |
| --- | --- | --- |
| Runtime and shader formats | 87 Python tests passed and 23 compiled gateway tests passed on Windows. Two Linux-only tests were skipped | Synthetic mapped PE with ordered TLS and Win32 IAT binding, typed file and time imports, scoped TLS, cross-module IAT and export lookups, CRT initializers, AMD64 function-table lookup, virtual memory, and DirectStorage reads into mapped memory and across logical 64 KiB XMem pages |
| Host probe | 3 tests passed | Synthetic package inventory and probe behavior. A local Windows probe also confirmed both GPUs and sampled USB I/O |
| Live-system components | 13 tests passed | Windows-hosted storage, Tk, audio, controller, console fallback and ISO export tests. Physical login on the corrected image remains open |
| Vulkan | 12,288 matching pixels per GPU, zero validation errors, 3,456 differences detected in the wrong-shader control | Synthetic textured triangle with separate texture and sampler descriptors on Radeon and RTX 3050 under Windows |
| RDNA2 lowering probe | 12,288 matching pixels per GPU, zero validation errors, 1,728 differences for alternate ISA input 3,456 for the wrong descriptor element, and 1,728 with the SCC branch inverted | Original DXContainer fixture through selected RDNA2 scalar and vector operations, SPIR-V and Vulkan on Windows |

The project owner reported all 14 gateway tests in the previous validation set passing in 3.447 seconds on Debian 13.5 under WSL2, including two-worker static TLS through GS. The owner also reported producing and copying a 962 MiB ISO to Windows. A later owner-reported Debian 13.5 WSL2 run passed all 18 native tests and 86 Python tests, with one Python test skipped. The current revision adds host CRT bindings, explicit process parameters, dependency-first DLL attach, critical sections and condition-variable tests. See [import coverage](IMPORT_STATUS.md) for the current metadata and behavior results.

Run `python -m runtime.startup_check path/to/local.exe --dependencies --stage-image` to inspect an AMD64 PE and summarize missing symbol candidates, TLS, load configuration and unwind metadata. The optional flags inspect adjacent DLL exports and verify relocations and TLS in a non-executable memory copy. The command opens the title files read-only.

Open issues include Linux validation of the latest gateway changes, title import coverage, Windows AMD64 exception dispatch, lazy delay-load dispatch, game-facing DirectStorage interface verification, BCPack, full XMem attributes, Xbox shader instruction and resource coverage, physical Linux drivers, game audio and controls, and game save/load. There are no verified gameplay FPS figures.

RikoOS Native source is available under the [MIT License](LICENSE).

[Architecture](ARCHITECTURE.md) · [Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [Licenses and provenance](LICENSES.md) · [Publishing source updates](RELEASING.md)
