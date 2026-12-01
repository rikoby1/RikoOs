"""Compile upstream Strata kernels with a standalone local worker."""
import argparse
import json
from pathlib import Path
import subprocess
import tomllib

from .check import BUILD


DRIVER = """use strata_local_eval::{compile_rdna2_to_spirv, test_kernels};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let directory = std::env::args_os().nth(1).ok_or("missing output directory")?;
    for (name, code) in [
        ("uniform", test_kernels::uniform_do_while_sum()),
        ("divergent", test_kernels::divergent_exec_loop()),
    ] {
        let output = compile_rdna2_to_spirv(&code, [64, 1, 1])?;
        let bytes: Vec<_> = output.spirv.iter().flat_map(|word| word.to_le_bytes()).collect();
        std::fs::write(std::path::Path::new(&directory).join(format!("{name}.spv")), bytes)?;
    }
    Ok(())
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    provider = (source / "crates" / "strata-shader" / "src" / "lib.rs").resolve(strict=True)
    with (source / "Cargo.lock").open("rb") as lock:
        packages = tomllib.load(lock)["package"]
    shader = next(package for package in packages if package["name"] == "strata-shader")
    versions = [package["version"] for package in packages if package["name"] == "thiserror"]
    selected = [version for version in versions if f"thiserror {version}" in shader["dependencies"]]
    if not selected and "thiserror" in shader["dependencies"] and len(versions) == 1:
        selected = versions
    if len(selected) != 1:
        raise ValueError("Cannot identify the upstream strata-shader thiserror dependency")

    directory = BUILD.with_name(BUILD.name + "-strata")
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory / "Cargo.toml"
    manifest.write_text(
        '[package]\nname="strata-local-eval"\nversion="0.0.0"\nedition="2024"\nlicense="GPL-3.0-or-later"\n'
        f'[lib]\npath={json.dumps(provider.as_posix(), ensure_ascii=False)}\n'
        '[[bin]]\nname="strata-shader-eval"\npath="main.rs"\n'
        f'[dependencies]\nthiserror="={selected[0]}"\n', encoding="utf-8")
    (directory / "main.rs").write_text(DRIVER, encoding="utf-8")
    command = ["cargo", "run", "--manifest-path", manifest]
    if args.offline:
        command.append("--offline")
    subprocess.run([*command, "--", directory], check=True, timeout=180)
    for name in ("uniform", "divergent"):
        binary = directory / f"{name}.spv"
        subprocess.run(["spirv-val", "--target-env", "vulkan1.3", binary], check=True, timeout=30)
        print(f"{name}: {binary.stat().st_size} bytes, SPIR-V Vulkan 1.3 validation passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
