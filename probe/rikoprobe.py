"""Produce a local, machine-readable snapshot. Optional package reads require an explicit path."""
import argparse
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile
from xml.etree.ElementTree import ParseError

from directio import measure
from package import inventory


def command(*args):
    result = subprocess.run(args, capture_output=True, timeout=65, env=dict(os.environ, LC_ALL="C"))
    if result.returncode:
        raise RuntimeError(f"{args[0]} exited {result.returncode}")
    return result.stdout.decode("utf-8", "replace")


def sample(function, *args):
    try:
        return function(*args)
    except (OSError, ValueError, RuntimeError, ParseError, subprocess.TimeoutExpired) as e:
        return {"unavailable": str(e)}


def environment(model=""):
    if os.name == "nt":
        virtual_models = ("virtual machine", "virtualbox", "vmware", "kvm", "qemu", "parallels")
        return "windows_vm" if any(s in model.lower() for s in virtual_models) else "windows"
    if platform.system() != "Linux":
        raise RuntimeError("Unsupported OS")
    release = platform.release().lower()
    if "microsoft" in release or os.getenv("WSL_INTEROP"):
        return "wsl2" if "wsl2" in release else "wsl_unspecified"
    try:
        result = subprocess.run(["systemd-detect-virt"], capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return "linux_virtualization_unverified"
    label = result.stdout.decode().strip()
    if result.returncode == 1 and label == "none":
        return "linux_native_reported"
    return "linux_virtualized_" + label if label else "linux_virtualization_unverified"


def linux():
    def read(p):
        return p.read_text().strip()
    physical = Path("/sys/class/dmi/id")
    syscpu = Path("/sys/devices/system/cpu")
    sensors = []
    for d in Path("/sys/class/hwmon").glob("hwmon*"):
        for p in sorted(d.glob("temp*_input")):
            label = p.with_name(p.name.replace("_input", "_label"))
            sensors.append({"driver": read(d / "name"), "channel": read(label) if label.exists() else p.name,
                            "milli_c": sample(read, p)})
    displays = []
    for p in Path("/sys/class/drm").glob("card*-*/status"):
        if read(p) == "connected":
            displays.append({"connector": p.parent.name, "gpu": (p.parent / "device").resolve().name})
    usb = Path("/sys/bus/usb/devices")
    return {"model": sample(read, physical / "product_name"), "manufacturer": sample(read, physical / "sys_vendor"),
            "cpu": json.loads(command("lscpu", "--json")),
            "cache": sample(lambda: json.loads(command("lscpu", "--json", "--caches"))),
            "online_cpus": read(syscpu / "online"), "topology": [
                {"cpu": p.parent.name, "siblings": read(p / "thread_siblings_list"),
                 "package": read(p / "physical_package_id")} for p in sorted(syscpu.glob("cpu[0-9]*/topology"))],
            "memory_bytes": {k: int(v) * 1024 for k, v in re.findall(r"^(MemTotal|MemAvailable):\s+(\d+)",
                                                                      read(Path("/proc/meminfo")), re.M)},
            "sensors": sensors, "displays": displays,
            "usb_devices": [{"port": p.name, "path": str(p.resolve()), "speed_Mbit_s": sample(read, p / "speed")}
                            for p in sorted(usb.glob("*")) if (p / "speed").is_file()]}


def linux_volume(path):
    source = command("findmnt", "--noheadings", "--target", str(path), "--output", "SOURCE").strip().split("[")[0]
    devices = json.loads(command("lsblk", "--json", "--inverse", "--output", "NAME,MODEL,TRAN,TYPE", source))
    def usb(node):
        return node.get("tran") == "usb" or any(usb(n) for n in node.get("children", []))
    return {"ancestors": devices["blockdevices"],
            "transport": "USB" if any(usb(n) for n in devices["blockdevices"]) else "unconfirmed"}


def vulkan_devices():
    data = command("vulkaninfo", "--text")
    devices = []
    for index, device in enumerate(re.split(r"(?m)^GPU\d+:\s*$", data)[1:]):
        fields = {k: v.strip() for k, v in re.findall(
            r"(?m)^\s*(deviceName|deviceType|apiVersion|driverName|driverInfo|vendorID|deviceID)\s*=\s*(.+)$", device)}
        # The full info format reports raw numeric versions with human strings in parentheses.
        extensions = re.findall(r"(?m)^\s+(VK_\S+)\s+: extension revision", device)
        fields["extensions"] = sorted(set(extensions))
        fields["shader_flags"] = {k: v == "true" for k, v in re.findall(
            r"(?m)^\s*(\w*[Ss]hader\w*)\s*=\s*(true|false)\s*$", device)}
        heaps, types = [], []
        for kind, i, body in re.findall(r"(?ms)^\s*memory(Heaps|Types)\[(\d+)\]:\s*\n(.*?)(?=^\s*memory(?:Heaps|Types)\[|^\S|\Z)", device):
            numbers = {k: int(v) for k, v in re.findall(r"(?m)^\s*(size|usage|budget|heapIndex)\s*=\s*(\d+)", body)}
            flags = re.findall(r"(?m)^\s*(MEMORY_(?:HEAP|PROPERTY)_\w+_BIT(?:_\w+)?)\s*$", body)
            (heaps if kind == "Heaps" else types).append(dict(numbers, index=int(i), flags=flags))
        fields.update(heaps=heaps, memory_types=types, enumeration_index=index)
        devices.append(fields)
    if not devices or any(not dev.get("deviceName") or not dev["heaps"] for dev in devices):
        raise ValueError("Unrecognized or incomplete vulkaninfo device format")
    return devices


def nvidia():
    keys = ("name", "driver_version", "pci.bus_id", "memory.total", "temperature.gpu", "power.draw",
            "pcie.link.gen.current", "pcie.link.width.current", "pcie.link.gen.max", "pcie.link.width.max")
    values = command("nvidia-smi", "--query-gpu=" + ",".join(keys), "--format=csv,noheader").splitlines()
    rows = [dict(zip(keys, r)) for r in csv.reader(values, skipinitialspace=True)]
    for row in rows:
        extra = command("nvidia-smi", "-q", "-i", row["pci.bus_id"])
        for key in ("Product Architecture", "Current Power Limit", "Default Power Limit", "Max Power Limit"):
            m = re.search(r"(?m)^\s*" + key + r"\s*:\s*(.+)$", extra)
            row[key] = m.group(1).strip() if m else None
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--game-root", type=Path)
    parser.add_argument("--read-benchmark", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    folder = args.game_root.resolve(strict=True) if args.game_root else None
    if folder and (output == folder or folder in output.parents):
        parser.error("Report must be outside the game directory")
    if args.read_benchmark and not folder:
        parser.error("--read-benchmark requires --game-root")
    if os.name == "nt":
        from winprobe import collect, volume
    else:
        collect, volume = linux, linux_volume
    started = datetime.now(timezone.utc).isoformat()
    hardware = sample(collect)
    report = {"schema": 1, "started_utc": started,
              "environment": environment(str(hardware.get("model", ""))), "kernel_release": platform.release(),
              "os_version": platform.version(), "hardware": hardware,
              "vulkan": sample(vulkan_devices), "nvidia": sample(nvidia)}
    report["unmeasured"] = {"cross_gpu_transfer": "not measured by probe",
                            "dual_usb_contention": "requires simultaneous boot USB and game storage workload",
                            "cpu_power_limit": "no calibrated processor power-limit provider",
                            "medium_technology": "USB bridge identity does not verify underlying flash technology"}
    if os.name == "nt":
        report["unmeasured"].update(cpu_temperature="no supported CPU sensor provider",
                                    integrated_gpu_power_temperature="no supported integrated GPU sensor provider")
    if folder:
        package = sample(inventory, folder)
        largest = None
        if isinstance(package, tuple):
            package, largest = package
        report["package"] = package
        driver = report["game_volume"] = sample(volume, folder)
        if args.read_benchmark:
            if driver.get("transport") != "USB":
                report["storage_benchmark"] = {"unavailable": "game volume USB ancestry unverified"}
            elif largest:
                report["storage_benchmark"] = sample(measure, largest)
            else:
                report["storage_benchmark"] = {"unavailable": "no verified regular package file"}
    report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".rikoprobe-", delete=False) as f:
        name = Path(f.name)
        try:
            f.write((json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            name.unlink(missing_ok=True)
            raise
    try:
        os.replace(name, output)
    finally:
        name.unlink(missing_ok=True)
    return int(any(isinstance(value, dict) and "unavailable" in value for value in report.values()))


if __name__ == "__main__":
    raise SystemExit(main())
