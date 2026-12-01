# Project status

Development is paused. This is the source-only shutdown checkpoint.

The recovery guide records clean setup commands, optional dependency revisions and a Git bundle restore path. [Restore and build](RESTORE.md)

## Verified on Windows AMD64

- Development checkpoint: 119 Python tests passed and 2 skipped. The source candidate passed 118 and skipped 2 after omitting a local title-analysis fixture. Native gateway: 61 passed and 2 skipped in each checkout. Hardware probe fixtures: 3 passed. Live-system fixtures: 13 passed.
- Synthetic DirectStorage, RDNA2 Wave64 and Vulkan integration ran on Radeon and RTX 3050 with matching reference pixels and zero Vulkan validation errors. The wrong-lane controls changed the expected pixels.
- The independent Scarlett Win64 client returned guest exit zero on RTX 3050. It used the base 2.4 device and v1.0/v1.1 root signatures, and verified rejection of unsupported GPU virtual memory configuration.
- The final native and graphics suites used separate Windows build directories. The live-system fixtures used a fresh Windows renderer in an isolated fixture directory.

The WSL service refused access during the final check. Prior operator-reported Debian/llvmpipe and physical USB results establish earlier milestones. Actual GTA VI startup rendering and gameplay remain unverified. [Evidence and environment](README.md#what-has-been-tested)

## Resume

Run the existing launcher verification and independent Scarlett fixture on Debian with an X11 or Xwayland display. Continue with the 14 direct and 51 adjacent P0 gaps, managed-worker static GS/TLS, live SEH/FH4 continuation and the Scarlett GPU address and command ABI. Audio, controls, save/load and a real game frame need title-level evidence. [Import status](IMPORT_STATUS.md) · [Roadmap](ROADMAP.md)

The optional dependencies remain separate and retain their upstream terms. [License and provenance](LICENSES.md)
