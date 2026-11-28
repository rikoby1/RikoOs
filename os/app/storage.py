"""USB game volumes. The mount point and policy are controlled by the live image."""
import os
import re
import stat
import subprocess
import time
import json
from contextlib import contextmanager
from pathlib import Path

ROOT = Path("/run/riko-media")
SYS = Path("/sys/class/block")
MEDIUM = Path("/run/live/medium")
DATA_ROOT = Path("/run/riko-data")
DATA_LABEL = "RIKO_DATA"
MOUNTS = {
    "ntfs": ("ntfs-3g", "ro,norecover,nosuid,nodev,noexec,allow_other"),
    "ext4": ("ext4", "ro,noload,nosuid,nodev,noexec"),
    "exfat": ("exfat", "ro,nosuid,nodev,noexec"),
}
MARKERS = ("MicrosoftGame.Config", "appxmanifest.xml", "game_scarlett_master.exe")


def parent_disk(node):
    return node.parent if (node / "partition").exists() else node


def usb_disk(disk):
    return any(re.fullmatch(r"usb\d+", part) for part in disk.parts)


def candidates(nodes, boot):
    if not usb_disk(boot):
        return []
    found = []
    for node in nodes:
        disk = parent_disk(node)
        if disk == boot or not usb_disk(disk):
            continue
        if not re.fullmatch(r"sd[a-z]+\d*", node.name):
            continue
        # Whole-disk exFAT/NTFS also occurs on removable devices.
        if node == disk and any(parent_disk(n) == disk and n != disk for n in nodes):
            continue
        if (node / "holders").is_dir() and any((node / "holders").iterdir()):
            continue
        found.append(node)
    return found


def inspect_folder(mount, relative):
    sub = Path(relative)
    if sub.is_absolute() or sub.anchor or ".." in sub.parts:
        raise ValueError("Seçim SSD köküne göre göreli olmalı.")
    folder = (mount / sub).resolve(strict=True)
    if not folder.is_relative_to(mount.resolve()) or folder.stat().st_dev != mount.stat().st_dev:
        raise ValueError("Klasör SSD dışında.")
    for marker in MARKERS:
        p = folder / marker
        if p.is_symlink() or not p.is_file() or p.stat().st_dev != mount.stat().st_dev:
            raise ValueError(f"Paket dosyası eksik veya geçersiz: {marker}")
    return folder


def detect_games(mount):
    result = []
    # Do not crawl the asset tree. Deeper layouts use the manual selector.
    for candidate in (Path("."), *(Path(p.name) for p in mount.iterdir() if p.is_dir() and not p.is_symlink())):
        try:
            result.append(inspect_folder(mount, candidate))
        except (ValueError, OSError):
            continue
    return result


def run(*args, fds=()):
    return subprocess.run(args, text=True, capture_output=True, check=True,
                          timeout=12, pass_fds=fds).stdout.strip()


@contextmanager
def block_descriptor(identity):
    node, sequence = identity
    fd = os.open("/dev/" + node.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        major_minor = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
        if not stat.S_ISBLK(info.st_mode) or (Path("/sys/dev/block") / major_minor).resolve(strict=True) != node:
            raise ValueError("Aygıt tarama sırasında değişti.")
        if (parent_disk(node) / "diskseq").read_text().strip() != sequence:
            raise ValueError("USB disk yeniden bağlandı.")
        yield fd, f"/proc/self/fd/{fd}"
    finally:
        os.close(fd)


def properties(fd, dev):
    info = run("blkid", "-p", "-o", "export", dev, fds=(fd,))
    return dict(line.split("=", 1) for line in info.splitlines() if "=" in line)


def mount_volume(identity, target):
    with block_descriptor(identity) as (fd, dev):
        props = properties(fd, dev)
        kind = props.get("TYPE")
        if props.get("LABEL") == DATA_LABEL:
            return "data" if kind == "ext4" and (identity[0] / "partition").exists() else None
        if kind not in MOUNTS:
            return False
        driver, options = MOUNTS[kind]
        target.mkdir(mode=0o755, exist_ok=True)
        if kind == "ntfs":
            run("ntfs-3g", dev, str(target), "-o", options, fds=(fd,))
        else:
            run("mount", "-i", "-c", "-t", driver, "-o", options, dev, str(target), fds=(fd,))
        return "media"


def scan(mounted, tried, data):
    # Inspect mount metadata only until the USB boot device is identified.
    if not MEDIUM.is_mount():
        raise ValueError("Canlı sistem USB kaynağı belirlenemedi.")
    device = MEDIUM.stat().st_dev
    boot = parent_disk((Path("/sys/dev/block") / f"{os.major(device)}:{os.minor(device)}").resolve(strict=True))
    nodes = [n.resolve(strict=True) for n in SYS.iterdir()]
    volumes = candidates(nodes, boot)
    identities = {n.name: (n, (parent_disk(n) / "diskseq").read_text().strip()) for n in volumes}
    data.intersection_update(identities.values())
    for name, identity in list(mounted.items()):
        if identities.get(name) != identity:
            run("umount", str(ROOT / name))
            del mounted[name]
    tried.intersection_update(identities.values())
    for name, identity in identities.items():
        if identity in tried or name in mounted:
            continue
        target = ROOT / name
        if target.is_mount():
            # Reconcile a pre-existing mount after the service restarted.
            run("umount", str(target))
        try:
            role = mount_volume(identity, target)
            if role == "media":
                mounted[name] = identity
            elif role == "data":
                data.add(identity)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"{name}: {exc}", flush=True)
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
                print(exc.stderr.strip(), flush=True)
        tried.add(identity)


def paired(game, data):
    return (game[0] != data[0] and game[1] == data[1] and
            parent_disk(game[0]) == parent_disk(data[0]) and
            usb_disk(parent_disk(game[0])) and
            all((node / "partition").exists() for node, _ in (game, data)))


def data_layout(root):
    allowed = {"lost+found", "RikoOS-Data"}
    for p in root.iterdir():
        if p.name not in allowed or p.is_symlink() or not p.is_dir():
            raise ValueError("Etiketli bölümün kökü yalnızca lost+found ve RikoOS-Data içerebilir.")


def free_bytes(path):
    info = os.statvfs(path)
    return info.f_bavail * info.f_frsize


def activate_data(identity, uid, gid):
    volume = DATA_ROOT / "volume"
    volume.mkdir(mode=0o755, exist_ok=True)
    with block_descriptor(identity) as (fd, dev):
        props = properties(fd, dev)
        if props.get("TYPE") != "ext4" or props.get("LABEL") != DATA_LABEL:
            raise ValueError("Veri bölümü tipi veya etiketi değişti.")
        safe = "nosuid,nodev,noexec"
        run("mount", "-i", "-c", "-t", "ext4", "-o", "ro,noload," + safe, dev, str(volume), fds=(fd,))
        try:
            data_layout(volume)
            info = volume.stat()
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError("Veri bölümünün kökü root denetiminde olmalı.")
            if free_bytes(volume) == 0:
                raise ValueError("RikoOS-Data bölümü dolu.")
        finally:
            run("umount", str(volume))
        run("mount", "-i", "-c", "-t", "ext4", "-o", "rw,errors=remount-ro," + safe, dev, str(volume), fds=(fd,))
        try:
            # Journal replay may have changed directory entries.
            data_layout(volume)
            info = volume.stat()
            if info.st_dev != os.fstat(fd).st_rdev or info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError("Veri bölümünün kimliği veya izinleri değişti.")
            path = volume / "RikoOS-Data"
            path.mkdir(mode=0o700, exist_ok=True)
            directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                if os.fstat(directory).st_uid not in (0, uid):
                    raise ValueError("Veri klasörünün sahibi farklı.")
                os.fchmod(directory, 0o700)
                os.fchown(directory, uid, gid)
            finally:
                os.close(directory)
        except BaseException:
            run("umount", str(volume))
            raise


def publish(state):
    tmp = DATA_ROOT / ".status"
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(DATA_ROOT / "status.json")


def game_volumes(mounted, uid):
    games = set()
    request = Path(f"/run/user/{uid}/riko-game.json")
    # The user may select a nested directory. Only parsed strings are consumed.
    selection = {}
    try:
        fd = os.open(request, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as data:
            if stat.S_ISREG(os.fstat(fd).st_mode) and os.fstat(fd).st_uid == uid:
                selected = json.loads(data.read(4097))
                if isinstance(selected, dict):
                    selection = selected
    except (OSError, ValueError):
        pass
    for name, identity in mounted.items():
        root = ROOT / name
        if not root.is_mount():
            continue
        if selection.get("volume") == name and isinstance(selection.get("folder"), str):
            try:
                inspect_folder(root, selection["folder"])
                return {identity}
            except (OSError, ValueError):
                pass
        if detect_games(root):
            games.add(identity)
    return games


def current_data(game_mount):
    status = json.loads((DATA_ROOT / "status.json").read_text(encoding="utf-8"))
    if not status.get("ready"):
        raise ValueError(status.get("reason", "Yazılabilir alan hazır değil."))
    volume = DATA_ROOT / "volume"
    part = (SYS / status["partition"]).resolve(strict=True)
    if (game_mount.name != status["game"] or not game_mount.is_mount() or not volume.is_mount()
            or (parent_disk(part) / "diskseq").read_text().strip() != status["sequence"]
            or volume.stat().st_dev != status["device"]):
        raise ValueError("Harici SSD bağlantısı veya kimliği değişti.")
    if free_bytes(volume) <= 0:
        raise ValueError("RikoOS-Data bölümü dolu.")
    if os.statvfs(volume).f_flag & os.ST_RDONLY:
        raise ValueError("Veri bölümü salt okunur.")
    return volume / "RikoOS-Data"


def main():
    import pwd
    mounted, tried, data = {}, set(), set()
    active = None
    rejected = None
    rejection = ""
    volume = DATA_ROOT / "volume"
    if volume.is_mount():
        publish({"ready": False, "reason": "Önceki oturum denetleniyor."})
        run("umount", str(volume))
    while True:
        try:
            scan(mounted, tried, data)
            user = pwd.getpwnam("riko")
            games = game_volumes(mounted, user.pw_uid) if data else set()
            pairs = [(g, d) for g in games for d in data if paired(g, d)]
            chosen = pairs[0] if len(pairs) == 1 else None
            if chosen != rejected:
                rejected = None
            if active != chosen and active:
                publish({"ready": False, "reason": "USB bağlantısı değişti."})
                run("umount", str(volume))
                active = None
            if chosen and not active and chosen != rejected:
                try:
                    activate_data(chosen[1], user.pw_uid, user.pw_gid)
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    rejected, rejection = chosen, str(exc)
                    raise
                active = chosen
            if active:
                game, part = active
                publish({"ready": True, "partition": part[0].name, "sequence": part[1],
                         "game": game[0].name, "device": volume.stat().st_dev})
            elif chosen and chosen == rejected:
                publish({"ready": False, "reason": rejection})
            else:
                publish({"ready": False, "reason": "Oyun SSD'sinde tek bir ayrı RIKO_DATA etiketli ext4 bölümü gerekli."})
        except (KeyError, OSError, ValueError, subprocess.SubprocessError) as exc:
            publish({"ready": False, "reason": str(exc)})
            print(str(exc), flush=True)
        time.sleep(3)


if __name__ == "__main__":
    main()
