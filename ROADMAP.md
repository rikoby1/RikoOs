# Development roadmap

1. **Boot validation.** Produce a Debian 13 ISO, record its checksum, boot a UEFI VM, then verify physical USB startup and internal disk isolation.
2. **Synthetic guest execution.** Validate imports, relocations and TLS. Connect a synthetic x64 title to DirectStorage enqueue, status and submit. Add tests for memory page ownership and failed requests.
3. **Rendering correctness.** Validate descriptor binding, texture layouts, pipeline creation and synchronization. Compare synthetic shader outputs on AMD and NVIDIA before testing authorized title content.
4. **Title integration.** Verify local input, sound, save/load, world streaming and stable rendering using authorized assets locally. Record reproducible scene conditions and real frame times.
5. **Optimization.** Investigate VRAM residency, shader loading, I/O and presentation only after reference output is reproducible. Compare the same scene and output settings before adopting changes.

A bootable ISO, passed synthetic scene and playable story mode are three separate milestones.
