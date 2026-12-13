"""Tools the assistant (rules or LLM) may call.

Every tool: takes no free-form arguments, returns the same envelope
    {"status": "ok" | "partial" | "unavailable", "data": {...}, "notes": [...]}
and never raises on missing hardware/tools. Missing info becomes an explicit 'unavailable'
so the answer layer can say "I don't know" instead of guessing.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
from dataclasses import dataclass
from typing import Callable

from . import fmt
from .parsers import (VENDOR_IDS, parse_dmidecode_memory, parse_lsblk, parse_lscpu,
                      parse_lspci_gpus, parse_meminfo)


def _ok(data, notes=None, status="ok"):
    return {"status": status, "data": data, "notes": notes or []}


def _unavailable(reason):
    return {"status": "unavailable", "data": {}, "notes": [reason]}


# ------------------------------------------------------------------ CPU
def get_cpu_info(ex, sysr):
    r = ex.run("lscpu")
    if not r.ok:
        return _unavailable(r.reason)
    d = parse_lscpu(r.stdout)
    d["max_ghz"] = round(d["max_mhz"] / 1000, 2) if d["max_mhz"] else None
    return _ok(d)


# ------------------------------------------------------------------ Memory
def _pow2_floor(n):
    return 1 << (n.bit_length() - 1) if n > 0 else 0


def memory_upgrade_advice(slots: dict) -> dict:
    """Deterministic arithmetic, so neither the router nor an LLM ever does the sums."""
    if slots["soldered"]:
        return {"possible": False, "reason": "memory looks soldered to the board (no user-replaceable slots)"}
    mx, inst = slots["max_capacity_bytes"], slots["installed_bytes"]
    if mx is None:
        return {"possible": None, "reason": "firmware did not report a maximum capacity"}
    headroom = mx - inst
    if headroom <= 0:
        return {"possible": False, "reason": "already at the maximum capacity the board reports"}
    free = slots["free_slots"]
    if free == 0:
        return {"possible": "replace", "headroom_bytes": headroom, "headroom": fmt.bytes_bin(headroom),
                "reason": "all slots are full; you would have to replace modules with bigger ones"}
    stick = _pow2_floor(headroom // free)  # module sizes are powers of two
    if stick < (1 << 30):
        return {"possible": False, "reason": "less than 1 GB of headroom left"}
    return {"possible": True, "free_slots": free, "headroom_bytes": headroom,
            "headroom": fmt.bytes_bin(headroom), "max_stick_bytes": stick,
            "max_stick": fmt.bytes_bin(stick)}


def get_memory_info(ex, sysr):
    txt = sysr.read("/proc/meminfo")
    if not txt:
        return _unavailable("/proc/meminfo could not be read")
    mi = parse_meminfo(txt)
    data = {
        "os_visible": fmt.bytes_bin(mi.get("MemTotal")),
        "os_visible_bytes": mi.get("MemTotal"),
        "available": fmt.bytes_bin(mi.get("MemAvailable")),
        "swap": fmt.bytes_bin(mi.get("SwapTotal")),
        "slots": None,
    }
    notes = []
    r = ex.run("dmidecode_memory")
    if not r.ok:
        notes.append(f"Slot and maximum-capacity info unavailable: {r.reason}")
        return _ok(data, notes, status="partial")
    parsed = parse_dmidecode_memory(r.stdout)
    devs = parsed["devices"]
    if not devs:
        notes.append("dmidecode returned no memory-device entries (common in VMs)")
        return _ok(data, notes, status="partial")
    populated = [d for d in devs if d["installed"]]
    caps = [a["max_capacity_bytes"] for a in parsed["arrays"] if a["max_capacity_bytes"]]
    installed = sum(d["size_bytes"] for d in populated)
    soldered = bool(populated) and all(
        (d["form_factor"] or "").lower() in {"row of chips", "chip", "die"} for d in populated)
    slots = {
        "total_slots": len(devs), "populated_slots": len(populated), "free_slots": len(devs) - len(populated),
        "installed_bytes": installed, "installed": fmt.bytes_bin(installed),
        "max_capacity_bytes": sum(caps) if caps else None,
        "max_capacity": fmt.bytes_bin(sum(caps)) if caps else None,
        "soldered": soldered,
        "modules": [{"locator": d["locator"], "size": fmt.bytes_bin(d["size_bytes"]), "type": d["type"],
                     "form_factor": d["form_factor"], "speed_mts": d["speed_mts"],
                     "manufacturer": d["manufacturer"]} for d in populated],
    }
    slots["upgrade"] = memory_upgrade_advice(slots)
    data["slots"] = slots
    notes.append("Maximum capacity is what the firmware reports; confirm in the laptop's spec sheet before buying.")
    return _ok(data, notes)


# ------------------------------------------------------------------ Storage
def get_storage_info(ex, sysr):
    r = ex.run("lsblk")
    if not r.ok:
        return _unavailable(r.reason)
    try:
        disks = parse_lsblk(r.stdout)
    except (ValueError, KeyError):
        return _unavailable("could not parse lsblk output")
    cpu = ex.run("lscpu")
    in_vm = cpu.ok and "Hypervisor vendor" in cpu.stdout  # VMs and WSL2 report SSD/HDD flags unreliably
    for d in disks:
        d["size"] = fmt.bytes_dec(d["size_bytes"])
        if in_vm and d["kind"] in {"ssd", "hdd"}:
            d["kind"] = "virtual"
    data = {"disks": disks}
    try:
        u = shutil.disk_usage("/")
        data["root_filesystem"] = {"total": fmt.bytes_dec(u.total), "free": fmt.bytes_dec(u.free),
                                   "used": fmt.bytes_dec(u.used)}
    except OSError:
        pass
    if not disks:
        return _ok(data, ["no physical disks reported"], status="partial")
    return _ok(data)


# ------------------------------------------------------------------ GPU
def get_gpu_info(ex, sysr):
    r = ex.run("lspci")
    if r.ok:
        gpus = parse_lspci_gpus(r.stdout)
        for g in gpus:
            g["driver"] = None
        if gpus:
            return _ok({"gpus": gpus})
        return _ok({"gpus": []}, ["lspci lists no display controller"], status="partial")
    # Fallback: sysfs ids only (no names without pci.ids)
    gpus = []
    for card in sysr.glob("/sys/class/drm/card[0-9]*"):
        if not re.match(r"^card\d+$", os.path.basename(card)):
            continue
        vid = sysr.read(f"{card}/device/vendor")
        did = sysr.read(f"{card}/device/device")
        if vid:
            gpus.append({"vendor": VENDOR_IDS.get(vid.lower(), f"vendor id {vid}"),
                         "device": f"device id {did}" if did else None,
                         "driver": sysr.driver_name(f"{card}/device")})
    if gpus:
        return _ok({"gpus": gpus}, [f"{r.reason}; used /sys/class/drm (model names unavailable)"], status="partial")
    return _unavailable(f"{r.reason}, and no GPU found under /sys/class/drm")


# ------------------------------------------------------------------ Battery
def _num(sysr, path):
    v = sysr.read(path)
    return int(v) if v and v.lstrip("-").isdigit() else None


def get_battery_info(ex, sysr):
    bats = [p for p in sysr.glob("/sys/class/power_supply/BAT*")]
    if not bats:
        return _unavailable("no battery found (desktop, VM, or not exposed)")
    out = []
    for b in bats:
        full = _num(sysr, f"{b}/energy_full") or _num(sysr, f"{b}/charge_full")
        design = _num(sysr, f"{b}/energy_full_design") or _num(sysr, f"{b}/charge_full_design")
        out.append({
            "name": os.path.basename(b),
            "charge_percent": _num(sysr, f"{b}/capacity"),
            "status": sysr.read(f"{b}/status"),
            "health_percent": round(100 * full / design) if full and design else None,
            "cycle_count": _num(sysr, f"{b}/cycle_count"),
        })
    return _ok({"batteries": out})


# ------------------------------------------------------------------ System / OS
def get_system_info(ex, sysr):
    dmi = {k: sysr.read(f"/sys/class/dmi/id/{k}") for k in
           ("sys_vendor", "product_name", "product_version", "bios_version", "bios_date")}
    osr = {}
    for line in (sysr.read("/etc/os-release") or "").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            osr[k] = v.strip('"')
    data = {
        "manufacturer": dmi["sys_vendor"], "model": dmi["product_name"], "model_version": dmi["product_version"],
        "bios_version": dmi["bios_version"], "bios_date": dmi["bios_date"],
        "os": osr.get("PRETTY_NAME"), "kernel": platform.release(), "architecture": platform.machine(),
    }
    if not any(v for v in dmi.values()):
        return _ok(data, ["hardware model not exposed via DMI (VM or container?)"], status="partial")
    return _ok(data)


# ------------------------------------------------------------------ registry
@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    fn: Callable


TOOLS = {t.name: t for t in [
    Tool("get_cpu_info", "CPU model, cores, threads, max clock.", get_cpu_info),
    Tool("get_memory_info", "RAM: OS-visible size, installed modules, slots used/free, max supported capacity "
                            "and a precomputed upgrade recommendation.", get_memory_info),
    Tool("get_storage_info", "Physical disks: size, type (nvme/ssd/hdd), model, plus free space on /.", get_storage_info),
    Tool("get_gpu_info", "Graphics devices (integrated and discrete).", get_gpu_info),
    Tool("get_battery_info", "Battery charge, status and health.", get_battery_info),
    Tool("get_system_info", "Laptop manufacturer/model, BIOS, OS and kernel.", get_system_info),
]}


def call_tool(name: str, args, ex, sysr) -> dict:
    """Single choke point for tool execution. Rejects unknown tools and any arguments."""
    tool = TOOLS.get(name)
    if tool is None:
        return {"status": "error", "data": {}, "notes": [f"unknown tool '{name}'"]}
    if args:
        return {"status": "error", "data": {}, "notes": [f"tool '{name}' takes no arguments"]}
    return tool.fn(ex, sysr)


def tool_schemas():
    """JSON-schema tool definitions in the OpenAI/Ollama function-calling format."""
    return [{"type": "function", "function": {
        "name": t.name, "description": t.description,
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}}
        for t in TOOLS.values()]
