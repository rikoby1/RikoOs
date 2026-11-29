# Contributing to RikoOS Native

Pick a scoped task from the [roadmap](ROADMAP.md). Open an issue for a reproducible defect or proposed interface change. Include the subsystem, expected and observed behavior, the shortest test command and a synthetic fixture when possible. Keep pull requests focused and explain which contract changed.

## Validation

- Run the relevant [test commands](README.md#develop-and-test). Record the host as physical Linux, WSL2, VM or Windows, and state any skips or unavailable tools.
- For runtime changes, test success and failure through the guest ABI when applicable. Identify whether evidence comes from a static match, a synthetic fixture or authorized local title behavior.
- For Vulkan changes, record the GPU, driver, validation result, expected pixel or buffer comparison and any intentional failure control. Use vendor-specific features only when the device reports support.
- For disk or boot tests, use dedicated removable media or an isolated VM without host disk passthrough. Keep game volumes read-only.

## Source, license and privacy

- Submit original contributions under the project's MIT License. Cite external references with the URL, revision, relevant file or specification section and license. Record reused material and required notices in [LICENSES.md](LICENSES.md). Discuss licensing before bringing external implementation code into the project.
- Use synthetic fixtures that can be redistributed. Keep game files and extracts, Xbox system files, saves, raw hardware reports, serials, local paths, personal information, tokens, ISO images and build outputs out of commits, attachments and public logs.
- Report precise failures. An unsupported API should return or report the appropriate error, and a static provider match should carry its own evidence label.

Maintainers prepare public source updates in a separate checkout and review the staged files and their history before publishing. [Release workflow](RELEASING.md)
