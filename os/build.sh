#!/bin/sh
set -eu
src=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
sh "$src/prepare-builder.sh" --check
test "$(id -u)" = 0 || { echo 'live-build chroot için root gerekli.' >&2; exit 1; }
# A fresh directory prevents stale live-build state and accidental overwrites.
build=$(mktemp -d "$src/build-XXXXXXXX")
# Check the actual builder's Linux calling convention before image creation.
(
    cd "$src/.."
    RIKO_NATIVE_BUILD_DIR="$build/native-check" python3 -m runtime.check_native_gateway -v
    python3 -m unittest discover -s tests
)
cd "$build"
cmake -S "$src/../graphics" -B native-gpu -DCMAKE_BUILD_TYPE=Release
cmake --build native-gpu --parallel 2
bootargs="boot=live components live-media=removable-usb nopersistence noeject noresume systemd.gpt_auto=0 rd.systemd.gpt_auto=0 module_blacklist=nvme,ahci username=riko hostname=riko-os locales=C.UTF-8"
lb config --ignore-system-defaults --mode debian --distribution trixie \
  --architecture amd64 --binary-image iso-hybrid --bootloaders grub-efi \
  --uefi-secure-boot enable --debian-installer none --apt-recommends false \
  --archive-areas 'main non-free-firmware' --bootappend-live "$bootargs" \
  --bootappend-live-failsafe "$bootargs nomodeset" --checksums sha256
cp -R "$src/config/." config/
chmod 755 config/hooks/live/*.hook.chroot
install -d config/includes.chroot/opt/riko
install -m 644 "$src"/app/*.py config/includes.chroot/opt/riko/
gpu=config/includes.chroot/opt/riko/gpu
install -d "$gpu"
install -m 755 native-gpu/rikogpu "$gpu/"
install -m 644 native-gpu/scene.*.spv "$gpu/"
install -d config/includes.chroot/opt/riko/probe
install -m 644 "$src"/../probe/*.py config/includes.chroot/opt/riko/probe/
install -d config/includes.chroot/opt/riko/runtime
for module in saves stream pages xmem scarlett_storage asset_files file_calls pe_image guest native_exports import_inventory; do
    install -m 644 "$src/../runtime/$module.py" config/includes.chroot/opt/riko/runtime/
done
lb build
sha256sum live-image-amd64.hybrid.iso > image.sha256
echo "$build/live-image-amd64.hybrid.iso"
