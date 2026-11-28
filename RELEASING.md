# Publishing source updates

The public repository has its own history. Keep a local checkout of its `main` branch and use it for publication. The private development repository contains local reports and earlier commit metadata.

1. Fetch public `main` and bring the public checkout up to date with a fast-forward merge. Keep any public contributions already merged there.
2. Copy or apply only the reviewed source and documentation diff. Stage specific paths. Inspect added files even if the private repository already tracks them. Preserve `LICENSE` and record the provenance and license of any new external code in `LICENSES.md`.
3. Review `git diff --cached --check`, `git diff --cached` and the staged path list. Screen for credentials, personal identifiers, local paths, device reports, logs, build outputs and game or console files. Run the relevant tests from the README and describe their environment.
4. Commit in the public checkout using a project identity or an approved public GitHub noreply address. Check both author and committer metadata. Before pushing, review every commit and file being introduced to public `main`.
5. Push only the public checkout's `main` with `git push origin refs/heads/main:refs/heads/main`. A divergent branch requires review and reconciliation. Confirm the resulting remote commit with `git ls-remote origin refs/heads/main`.

Treat a boot image as its own distribution. Audit package and firmware notices, corresponding source obligations and checksums before uploading any binary release.
