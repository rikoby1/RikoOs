# Contributing

Once the maintainers publish the project license, use issues for reproducible bugs and pull requests for focused changes. Include the affected module, test command, expected result and observed result. Use synthetic fixtures where possible and state which host and GPU produced any measurements.

- Run the relevant commands in the root README. For renderer changes, preserve reference output and run with Vulkan validation.
- Identify native Linux, VM, WSL and Windows results explicitly. Report actual rendered frames separately from generated frames.
- Use minimal synthetic inputs for regressions. Keep game files, console binaries, raw hardware reports, saves, private paths, account data and credentials out of patches, logs and issues.
- Cite technical references. Before copying or adapting third-party source, identify upstream, revision, file and license and preserve required notices.
- Keep disk and firmware tests isolated. Use dedicated media and avoid host disk passthrough in VM boot tests.

Project licensing is pending owner approval in this review snapshot. Code contributions should wait until the outbound and inbound terms are published.
