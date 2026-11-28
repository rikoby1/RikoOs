#!/bin/bash
# Copy only source and build inside WSL's Linux filesystem.
set -euo pipefail

mode=${1:---check}
if [[ $# -gt 1 || ( $mode != --check && $mode != --iso ) ]]; then
    echo "Usage: bash os/wsl-build.sh [--check|--iso]" >&2
    exit 2
fi
if [[ $(uname -s) != Linux || $(uname -r) != *microsoft* ]]; then
    echo "Run this script in the Debian WSL terminal." >&2
    exit 1
fi
source_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
home_path=$(realpath -e -- "${HOME:?WSL home is required}")
if [[ $(stat -f -c %T -- "$home_path") != ext2/ext3 ]]; then
    echo "WSL home must be on the distribution's Linux filesystem." >&2
    exit 1
fi

work=$(mktemp -d "$home_path/rikoos-build-XXXXXXXX")
mkdir -p "$source_root/.build/linux"
results=$(mktemp -d "$source_root/.build/linux/run-XXXXXXXX")
echo "Linux source and build: $work"
echo "Windows-visible results: $results"

tar -C "$source_root" --exclude='build' --exclude='build-*' --exclude='__pycache__' \
    -cf - graphics os probe runtime tests | tar -C "$work" -xf -
(
    cd "$work"
    uname -sr
    cat /etc/debian_version
    if [[ $mode == --check ]]; then
        python3 -m runtime.check_native_gateway -v
        python3 -m unittest discover -s tests
    else
        if [[ $(id -u) == 0 ]]; then
            sh os/build.sh
        else
            sudo sh os/build.sh
        fi
        mapfile -t images < <(find os -maxdepth 2 -name live-image-amd64.hybrid.iso -type f)
        if [[ ${#images[@]} != 1 ]]; then
            echo "Expected one hybrid ISO, found ${#images[@]}." >&2
            exit 1
        fi
        iso=${images[0]}
        (
            cd "$(dirname -- "$iso")"
            sha256sum -c image.sha256
            cp -- "$(basename -- "$iso")" image.sha256 "$results/"
        )
        (cd "$results" && sha256sum -c image.sha256)
    fi
) 2>&1 | tee "$results/session.log"
