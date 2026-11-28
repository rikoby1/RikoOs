"""Aggregate local package metadata; don't extract or copy game assets."""
from collections import Counter
import os
from pathlib import Path
import stat
import xml.etree.ElementTree as ET


def ordinary(path):
    info = path.lstat()
    return not (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400)


def xml(path):
    if not ordinary(path) or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Refusing linked or oversized XML")
    return ET.parse(path).getroot()


def files(folder):
    def failed(error):
        raise error
    if not ordinary(folder):
        raise ValueError("Linked package root")
    for base, dirs, names in os.walk(folder, onerror=failed, followlinks=False):
        base = Path(base)
        dirs[:] = [d for d in dirs if ordinary(base / d)]
        for name in names:
            p = base / name
            if ordinary(p) and p.is_file():
                yield p


def inventory(folder):
    counts, sizes, archives = Counter(), Counter(), {}
    largest, largest_size = None, 0
    for path in files(folder):
        length = path.stat().st_size
        ext = path.suffix.lower()
        counts[ext] += 1
        sizes[ext] += length
        if ext == ".rpf" and path.parent == folder:
            archives[path.name] = length
        if length > largest_size:
            largest, largest_size = path, length
    config = xml(folder / "MicrosoftGame.Config")
    tags = lambda root: ((node.tag.rpartition("}")[2], node) for node in root.iter())
    cfg = {tag: node.text for tag, node in tags(config)
           if tag in ("XboxLockhartTitleMemory", "XboxAnacondaTitleMemory", "SMTEnabled")}
    executables = [{key: n.get(key) for key in ("Name", "TargetDeviceFamily")} for tag, n in tags(config)
                   if tag == "Executable"]
    manifest = xml(folder / "appxmanifest.xml")
    platform = [dict(n.attrib) for tag, n in tags(manifest) if tag == "TargetDeviceFamily"]
    version = next((n.get("Version") for tag, n in tags(manifest) if tag == "Identity"), None)
    layouts = [dict(Counter(tag for tag, _ in tags(xml(p)))) for p in folder.glob("layout*.xml")]
    deps = []
    for item in executables:
        name = item["Name"]
        if not name or Path(name).name != name or not ordinary(folder / name):
            raise ValueError("Invalid executable filename")
        try:
            import pefile
        except ImportError:
            deps.append({"unavailable": "optional pefile module unavailable"})
            continue
        with pefile.PE(str(folder / name), fast_load=True) as pe:
            pe.parse_data_directories([1, 13])
            libs = lambda key: sorted({ent.dll.decode("ascii", "replace") for ent in getattr(pe, key, [])})
            deps.append({"machine": hex(pe.FILE_HEADER.Machine), "imports": libs("DIRECTORY_ENTRY_IMPORT"),
                         "delay_imports": libs("DIRECTORY_ENTRY_DELAY_IMPORT")})
    return {"regular_files": sum(counts.values()), "bytes": sum(sizes.values()), "extensions": dict(counts),
            "bytes_per_extension": dict(sizes), "root_rpf_bytes": archives, "config": cfg,
            "executables": executables, "manifest_version": version,
            "target_families": platform, "layout_element_counts": layouts, "static_dependencies": deps}, largest
