"""Pure functions: raw text -> structured dicts. No I/O, so they are easy to test with fixtures."""
from __future__ import annotations

import json
import re
import shlex

_UNIT = {"bytes": 1, "kb": 1 << 10, "mb": 1 << 20, "gb": 1 << 30, "tb": 1 << 40}


def parse_size(s):
    """'16 GB' / '8192 MB' -> bytes (binary units, as dmidecode uses). None if not a size."""
    if not s:
        return None
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(bytes|kB|MB|GB|TB)\s*$", s, re.I)
    return int(float(m.group(1)) * _UNIT[m.group(2).lower()]) if m else None


def _int(s):
    m = re.search(r"\d+", s or "")
    return int(m.group()) if m else None


def _val(s):
    """dmidecode uses placeholder strings for missing data; treat them as None."""
    if s is None or s.strip().lower() in {"", "unknown", "not specified", "none", "n/a", "to be filled by o.e.m."}:
        return None
    return s.strip()


# ---------------------------------------------------------------- lscpu
def parse_lscpu(text: str) -> dict:
    kv = {}
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            kv.setdefault(k.strip(), v.strip())
    sockets = _int(kv.get("Socket(s)"))
    cps = _int(kv.get("Core(s) per socket"))
    tpc = _int(kv.get("Thread(s) per core"))
    logical = _int(kv.get("CPU(s)"))
    cores = sockets * cps if sockets and cps else None
    mhz = lambda k: round(float(kv[k])) if k in kv and re.match(r"^[\d.]+$", kv[k]) else None
    return {
        "model": kv.get("Model name"),
        "vendor": kv.get("Vendor ID"),
        "architecture": kv.get("Architecture"),
        "physical_cores": cores,
        "threads_per_core": tpc,
        "logical_cpus": logical,
        "max_mhz": mhz("CPU max MHz"),
        "min_mhz": mhz("CPU min MHz"),
        "l2_cache": kv.get("L2 cache"),
        "l3_cache": kv.get("L3 cache"),
        "hypervisor": kv.get("Hypervisor vendor"),
    }


# ---------------------------------------------------------------- /proc/meminfo
def parse_meminfo(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        m = re.match(r"^(\w+):\s+(\d+)\s*kB", line)
        if m:
            out[m.group(1)] = int(m.group(2)) * 1024
    return out


# ---------------------------------------------------------------- dmidecode -t memory
def parse_dmidecode_memory(text: str) -> dict:
    """Return {'arrays': [...], 'devices': [...]} from `dmidecode -t memory` output."""
    arrays, devices = [], []
    for block in re.split(r"\n\s*\n", text):
        hdr, kv = None, {}
        for line in block.splitlines():
            if not line.strip() or line.startswith("Handle"):
                continue
            if not line.startswith((" ", "\t")):
                hdr = line.strip()
            elif ":" in line:
                k, v = line.split(":", 1)
                kv[k.strip()] = v.strip()
        if hdr == "Physical Memory Array":
            arrays.append({
                "max_capacity_bytes": parse_size(_val(kv.get("Maximum Capacity"))),
                "slots": _int(kv.get("Number Of Devices")),
                "use": kv.get("Use"),
            })
        elif hdr == "Memory Device":
            size_raw = kv.get("Size", "")
            installed = "no module" not in size_raw.lower() and parse_size(size_raw) is not None
            devices.append({
                "locator": _val(kv.get("Locator")),
                "installed": installed,
                "size_bytes": parse_size(size_raw) if installed else None,
                "type": _val(kv.get("Type")),
                "form_factor": _val(kv.get("Form Factor")),
                "speed_mts": _int(_val(kv.get("Configured Memory Speed")) or _val(kv.get("Speed"))),
                "manufacturer": _val(kv.get("Manufacturer")),
            })
    return {"arrays": arrays, "devices": devices}


# ---------------------------------------------------------------- lsblk -J
def _truthy(v):
    return v is True or str(v).lower() in {"1", "true"}


def parse_lsblk(text: str) -> list:
    disks = []
    for d in json.loads(text).get("blockdevices", []):
        name = d.get("name", "")
        if d.get("type") != "disk" or re.match(r"^(zram|ram|loop|fd)\d*$", name):
            continue
        size = int(d["size"]) if d.get("size") not in (None, "") else None
        if not size:
            continue
        tran = d.get("tran")
        rota = d.get("rota")
        if name.startswith("nvme") or tran == "nvme":
            kind = "nvme"
        elif tran == "virtio" or re.match(r"^x?vd[a-z]+$", name):
            kind = "virtual"  # VMs report the rotational flag unreliably, so don't claim SSD/HDD
        elif rota is None:
            kind = "unknown"
        else:
            kind = "hdd" if _truthy(rota) else "ssd"
        disks.append({
            "name": name, "size_bytes": size, "kind": kind, "transport": tran,
            "model": (d.get("model") or "").strip() or None, "removable": _truthy(d.get("rm")),
        })
    return disks


# ---------------------------------------------------------------- lspci -mm
_GPU_CLASSES = ("VGA compatible controller", "3D controller", "Display controller")


def parse_lspci_gpus(text: str) -> list:
    gpus = []
    for line in text.splitlines():
        try:
            t = shlex.split(line)
        except ValueError:
            continue
        if len(t) >= 4 and t[1] in _GPU_CLASSES:
            gpus.append({"slot": t[0], "class": t[1], "vendor": t[2], "device": t[3]})
    return gpus


VENDOR_IDS = {"0x8086": "Intel", "0x10de": "NVIDIA", "0x1002": "AMD", "0x1af4": "Red Hat (virtio)",
              "0x15ad": "VMware", "0x1234": "QEMU/Bochs"}
