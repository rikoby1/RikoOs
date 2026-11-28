#!/bin/sh
set -eu

case "${1:---check}" in
  --check|--install) mode="${1:---check}" ;;
  *) echo "Kullanım: sh os/prepare-builder.sh [--check|--install]" >&2; exit 2 ;;
esac
if [ "$#" -gt 1 ]; then
    echo "Tek bir çalışma modu seçin." >&2
    exit 2
fi
if [ "$(uname -s)" != Linux ] || [ ! -r /etc/os-release ]; then
    echo "Debian 13 amd64 derleme ortamı gerekiyor." >&2
    exit 1
fi
. /etc/os-release
if [ "${ID:-}" != debian ] || [ "${VERSION_CODENAME:-}" != trixie ] ||
    ! command -v dpkg >/dev/null || [ "$(dpkg --print-architecture)" != amd64 ]; then
    echo "Debian 13 amd64 derleme ortamı gerekiyor." >&2
    exit 1
fi

set -- live-build debootstrap xorriso squashfs-tools dosfstools mtools \
    grub-efi-amd64-bin grub-efi-amd64-signed shim-signed \
    build-essential cmake glslc spirv-tools libvulkan-dev python3 rustc ca-certificates
if [ "$mode" = --install ]; then
    if [ "$(id -u)" -ne 0 ]; then
        echo "Paket kurulumu için Debian derleme ortamında root gerekiyor." >&2
        exit 1
    fi
    # Download-only first so mirror failure does not leave partially configured packages.
    apt-get update
    apt-get install --no-install-recommends --download-only --yes "$@"
    apt-get install --no-install-recommends --no-download --yes "$@"
fi

missing=no
for package do
    status=$(dpkg-query -W -f='${Status}' "$package" 2>/dev/null) || status=""
    if [ "$status" != "install ok installed" ]; then
        echo "Eksik derleme paketi: $package" >&2
        missing=yes
    fi
done
[ "$missing" = no ] || exit 1
echo "Debian 13 amd64 derleme paketleri hazır."
