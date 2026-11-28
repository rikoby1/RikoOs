"""Read-only Windows hardware queries. No WMI service or administrator token required."""
import ctypes as c
from ctypes import wintypes as w
import re
import struct
import subprocess
import uuid
import winreg

k = c.WinDLL("kernel32", use_last_error=True)
k.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
k.CreateFileW.restype = w.HANDLE
k.CloseHandle.argtypes = (w.HANDLE,)
k.DeviceIoControl.argtypes = (w.HANDLE, w.DWORD, c.c_void_p, w.DWORD, c.c_void_p, w.DWORD, c.POINTER(w.DWORD), c.c_void_p)


def reg(key, field):
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as handle:
        return winreg.QueryValueEx(handle, field)[0].strip()


def topology():
    # Variable-size SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX records.
    n = w.DWORD()
    k.GetLogicalProcessorInformationEx(0xffff, None, c.byref(n))
    buf = c.create_string_buffer(n.value)
    if not k.GetLogicalProcessorInformationEx(0xffff, buf, c.byref(n)):
        raise c.WinError(c.get_last_error())
    raw = buf.raw
    cores, caches = [], []
    offset = 0
    mask_size = c.sizeof(c.c_void_p)
    while offset < len(raw):
        kind, size = struct.unpack_from("<II", raw, offset)
        if size < 8 or offset + size > len(raw):
            raise ValueError("Invalid topology record length")
        if kind in (0, 2):
            # GroupMask follows PROCESSOR_RELATIONSHIP (24 bytes) or CACHE_RELATIONSHIP (32).
            mask_pos = offset + (32 if kind == 0 else 40)
            group = struct.unpack_from("<H", raw, mask_pos + mask_size)[0]
            mask = int.from_bytes(raw[mask_pos:mask_pos + mask_size], "little")
            cpus = [i for i in range(mask_size * 8) if mask & (1 << i)]
            row = {"group": group, "logical_processors": cpus}
            if kind == 0:
                cores.append(row)
            else:
                level, assoc, line, capacity, cache_type = struct.unpack_from("<BBHII", raw, offset + 8)
                caches.append(dict(row, level=level, associativity=assoc, line_bytes=line,
                                   capacity_bytes=capacity, type=["unified", "instruction", "data", "trace"][cache_type]))
        offset += size
    return cores, caches


def memory():
    class Status(c.Structure):
        _fields_ = [("size", w.DWORD), ("load", w.DWORD)] + [(field, c.c_ulonglong) for field in
                   ("total", "available", "pagefile", "avail_pagefile", "virtual", "avail_virtual", "extended")]
    state = Status()
    state.size = c.sizeof(state)
    if not k.GlobalMemoryStatusEx(c.byref(state)):
        raise c.WinError(c.get_last_error())
    installed = c.c_ulonglong()
    return {"installed_bytes": installed.value * 1024 if k.GetPhysicallyInstalledSystemMemory(c.byref(installed)) else None,
            "visible_physical_bytes": state.total, "available_physical_bytes": state.available}


def device_chain(instance):
    cfg = c.windll.cfgmgr32
    node = w.DWORD()
    if cfg.CM_Locate_DevNodeW(c.byref(node), instance, 0):
        return []
    chain = []
    for _ in range(32):
        name = c.create_unicode_buffer(512)
        if cfg.CM_Get_Device_IDW(node, name, len(name), 0):
            break
        # Drop serials and instance-specific suffixes.
        chain.append("\\".join(name.value.split("\\")[:2]))
        parent = w.DWORD()
        if cfg.CM_Get_Parent(c.byref(parent), node, 0):
            break
        node = parent
    return chain


def devices(cls):
    result = subprocess.run(["pnputil", "/enum-devices", "/connected", "/class", cls],
                            capture_output=True, timeout=10)
    if result.returncode:
        return {"unavailable": f"pnputil exit {result.returncode}"}
    data = result.stdout.decode("oem", errors="replace")
    ids = re.findall(r"(?im)^.*?:\s*((?:PCI|USBSTOR|SCSI|DISPLAY|USB|HID|BTHENUM)\\\S+)\s*$", data)
    return [device_chain(i) for i in dict.fromkeys(ids)]


def volume(path):
    anchor = path.resolve().anchor.rstrip("\\")
    if not re.fullmatch("[A-Za-z]:", anchor):
        raise ValueError("Expected a local drive")
    handle = k.CreateFileW("\\\\.\\" + anchor, 0, 7, None, 3, 0, None)
    if handle == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        buf = c.create_string_buffer(4096)
        n = w.DWORD()
        if not k.DeviceIoControl(handle, 0x2d1400, bytes(12), 12, buf, len(buf), c.byref(n), None):
            raise c.WinError(c.get_last_error())
        bus = struct.unpack_from("<I", buf, 28)[0]
        def field(pos):
            i = struct.unpack_from("<I", buf, pos)[0]
            return buf.raw[i:n.value].split(b"\0")[0].decode("ascii", "replace").strip() if i else None
        return {"bus_type_code": bus, "transport": {7: "USB", 11: "SATA", 17: "NVMe"}.get(bus, "other"),
                "vendor": field(12), "product": field(16), "revision": field(20)}
    finally:
        k.CloseHandle(handle)


def usb_links():
    cfg = c.windll.cfgmgr32
    guid = c.create_string_buffer(uuid.UUID("f18a0e88-c30c-11d0-8815-00a0c906bed8").bytes_le)
    n = w.DWORD()
    if cfg.CM_Get_Device_Interface_List_SizeW(c.byref(n), guid, None, 0):
        raise OSError("USB hub interface enumeration failed")
    names = c.create_unicode_buffer(n.value)
    if cfg.CM_Get_Device_Interface_ListW(guid, None, names, len(names), 0):
        raise OSError("USB hub list changed")
    result = []
    for index, name in enumerate(filter(None, names[:].split("\0"))):
        hub = k.CreateFileW(name, 0, 3, None, 3, 0, None)
        if hub == c.c_void_p(-1).value:
            result.append({"hub": index, "error": c.get_last_error()})
            continue
        def query(function, request):
            buf = c.create_string_buffer(4096)
            buf[:len(request)] = request
            returned = w.DWORD()
            if not k.DeviceIoControl(hub, (0x22 << 16) | (function << 2), buf, len(buf),
                                     buf, len(buf), c.byref(returned), None):
                raise c.WinError(c.get_last_error())
            return buf.raw[:returned.value]
        try:
            ports = query(258, bytes(4))[6]
            for port in range(1, ports + 1):
                info = query(274, struct.pack("<I", port))
                if len(info) < 35 or struct.unpack_from("<I", info, 31)[0] != 1:
                    continue
                vid, pid = struct.unpack_from("<HH", info, 12)
                speed = {0: "low", 1: "full", 2: "high", 3: "super"}.get(info[23], "unknown")
                try:
                    flags = struct.unpack_from("<I", query(279, struct.pack("<IIII", port, 16, 4, 0)), 12)[0]
                    if flags & 4:
                        speed = "super_plus"
                    elif flags & 1:
                        speed = "super"
                except OSError:
                    pass
                result.append({"hub": index, "port": port, "vid": f"{vid:04x}", "pid": f"{pid:04x}", "speed": speed})
        except (OSError, IndexError, struct.error) as e:
            result.append({"hub": index, "error": str(e)})
        finally:
            k.CloseHandle(hub)
    return result


def collect():
    cores, cache = topology()
    features = {"sse": 6, "rdtsc": 8, "sse2": 10, "sse3": 13, "rdrand": 28,
                "rdtscp": 32, "sse4_1": 37, "sse4_2": 38, "avx": 39, "avx2": 40, "avx512f": 41}
    bios = r"HARDWARE\DESCRIPTION\System\BIOS"
    return {"manufacturer": reg(bios, "SystemManufacturer"), "model": reg(bios, "SystemProductName"),
            "cpu": {"model": reg(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString"),
                    "cores": cores, "caches": cache,
                    "os_isa_flags": {f: bool(k.IsProcessorFeaturePresent(i)) for f, i in features.items()}},
            "memory": memory(), "disk_ancestry": devices("DiskDrive"), "monitor_ancestry": devices("Monitor"),
            "usb_connections": usb_links()}
