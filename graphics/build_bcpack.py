"""Build RikoOS's BC1 worker using the core of a local bcpack-rs checkout."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tomllib

from .check import BUILD


def build_worker(source, directory):
    source = source.resolve(strict=True)
    directory = directory.resolve()
    with (source / "Cargo.lock").open("rb") as lock:
        dependencies = tomllib.load(lock)["package"]
    serde = next(item["version"] for item in dependencies if item["name"] == "serde_json")
    provider = (source / "src" / "lib.rs").resolve(strict=True)
    worker = Path(__file__).resolve().parents[1] / "runtime" / "bcpack_worker.rs"
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory / "Cargo.toml"
    content = (
        '[package]\nname="riko-bcpack"\nversion="0.1.0"\nedition="2021"\nlicense="MIT"\n'
        f'[lib]\nname="bcpack"\npath={json.dumps(provider.as_posix(), ensure_ascii=False)}\n'
        f'[[bin]]\nname="riko_bcpack"\npath={json.dumps(worker.as_posix(), ensure_ascii=False)}\n'
        '[features]\nttpf=[]\n'
        f'[dependencies]\nserde_json="={serde}"\n'
    )
    if not manifest.is_file() or manifest.read_text(encoding="utf-8") != content:
        manifest.write_text(content, encoding="utf-8")
    subprocess.run(["cargo", "build", "--offline", "--release", "--manifest-path", manifest],
                   check=True, timeout=180)
    return directory / "target" / "release" / ("riko_bcpack.exe" if sys.platform == "win32" else "riko_bcpack")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--build-dir", type=Path, default=BUILD.with_name(BUILD.name + "-bcpack"))
    args = parser.parse_args()
    print(build_worker(args.source, args.build_dir))


if __name__ == "__main__":
    main()
