"""Deterministic answer writers. They only read tool results, so they cannot invent specs."""
from __future__ import annotations

import re

NA = "Data unavailable"


def _why(res):
    return "; ".join(res.get("notes", [])) or "reason unknown"


def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def cpu_answer(res, q=""):
    if res["status"] == "unavailable":
        return f"{NA} for the CPU ({_why(res)})."
    d = res["data"]
    name = d.get("model") or f"{d.get('vendor') or 'unknown'} CPU (model name not reported)"
    bits = []
    if d.get("physical_cores"):
        bits.append(_plural(d["physical_cores"], "core"))
    if d.get("logical_cpus"):
        bits.append(_plural(d["logical_cpus"], "thread"))
    s = f"Your CPU is {name}"
    s += f" with {' / '.join(bits)}" if bits else ""
    s += f", up to {d['max_ghz']} GHz." if d.get("max_ghz") else "."
    if d.get("hypervisor"):
        s += f" Note: this is a virtual machine ({d['hypervisor']}), so these are virtual CPUs, not the host's."
    return s


def memory_answer(res, q="", upgrade=False):
    if res["status"] == "unavailable":
        return f"{NA} for memory ({_why(res)})."
    d, s = res["data"], res["data"].get("slots")
    if s is None:
        extra = " " + "; ".join(res["notes"]) if res["notes"] else ""
        if upgrade:
            return (f"The OS reports {d['os_visible']} of usable RAM, but I can't tell free slots or the maximum "
                    f"supported size ({NA}). {'; '.join(res['notes'])}.")
        return f"The OS reports {d['os_visible']} of usable RAM ({d['available']} currently available).{extra}"
    mods = ", ".join(f"{m['size']} {m['type'] or ''}{' ' + str(m['speed_mts']) + ' MT/s' if m['speed_mts'] else ''}".strip()
                     for m in s["modules"])
    if not upgrade:
        if s["soldered"]:
            return f"You have {s['installed']} of RAM, soldered to the board."
        return (f"You have {s['installed']} of RAM in {s['populated_slots']} of {s['total_slots']} slots ({mods}). "
                f"The OS sees {d['os_visible']} usable.")
    u = s["upgrade"]
    base = f"You have {s['installed']} in {s['populated_slots']} of {s['total_slots']} slots. "
    if u["possible"] is None:
        return base + f"I can't say how much you can add: {u['reason']} ({NA})."
    if u["possible"] is False:
        return base + f"No upgrade possible: {u['reason']}."
    mx = s["max_capacity"]
    kind = s["modules"][0]["type"] if s["modules"] else None
    match = f" Match the existing type ({kind}) and speed." if kind else ""
    if u["possible"] == "replace":
        return base + f"The board supports up to {mx}, but {u['reason']}.{match}"
    if u["free_slots"] == 1:
        add = f"add a stick of up to {u['max_stick']}"
    else:
        add = f"fill the {u['free_slots']} free slots with sticks of up to {u['max_stick']} each"
    return base + f"The board supports up to {mx}, so you can {add}.{match} (Max is as reported by firmware; check your spec sheet.)"


def storage_answer(res, q=""):
    if res["status"] == "unavailable":
        return f"{NA} for storage ({_why(res)})."
    disks = res["data"]["disks"]
    if not disks:
        return f"{NA}: no physical disks were reported."
    label = {"nvme": "NVMe SSD", "ssd": "SSD", "hdd": "hard disk (HDD)", "unknown": "disk (type not reported)",
             "virtual": "virtual disk (SSD/HDD type not detectable in a VM)"}
    lines = []
    for d in disks:
        model = f" ({d['model']})" if d["model"] else ""
        usb = ", removable" if d["removable"] else ""
        lines.append(f"{d['name']}: {d['size']} {label[d['kind']]}{model}{usb}")
    ql = q.lower()
    if "nvme" in ql:
        internal = [d for d in disks if not d["removable"]] or disks
        verdict = "Yes, " if any(d["kind"] == "nvme" for d in internal) else "No, "
        if any(d["kind"] in {"unknown", "virtual"} for d in internal) and not any(d["kind"] == "nvme" for d in internal):
            verdict = "I can't tell: "
        head = verdict
    else:
        head = ""
    s = head + "; ".join(lines) + "."
    fs = res["data"].get("root_filesystem")
    if fs and re.search(r"space|free|full|left", ql):
        s += f" The root filesystem has {fs['free']} free of {fs['total']}."
    return s


def gpu_answer(res, q=""):
    if res["status"] == "unavailable":
        return f"{NA} for graphics ({_why(res)})."
    gpus = res["data"]["gpus"]
    if not gpus:
        return f"{NA}: no graphics device was reported ({_why(res)})."
    parts = [f"{g['vendor']} {g['device']}".strip() if g.get("device") else g["vendor"] for g in gpus]
    s = ("You have " + _plural(len(parts), "graphics device") + ": " + "; ".join(parts) + ".")
    if res["status"] == "partial":
        s += " (" + _why(res) + ")"
    return s


def battery_answer(res, q=""):
    if res["status"] == "unavailable":
        return f"{NA} for the battery ({_why(res)})."
    out = []
    for b in res["data"]["batteries"]:
        s = f"{b['name']}: {b['charge_percent']}% ({(b['status'] or 'status unknown').lower()})" \
            if b["charge_percent"] is not None else f"{b['name']}: charge level {NA}"
        s += f", health {b['health_percent']}% of design capacity" if b["health_percent"] is not None else ""
        s += f", {b['cycle_count']} charge cycles" if b["cycle_count"] else ""
        out.append(s)
    return "; ".join(out) + "."


def system_answer(res, q=""):
    d = res["data"]
    ql = q.lower()
    model = " ".join(x for x in (d.get("manufacturer"), d.get("model")) if x)
    parts = []
    if re.search(r"\b(os|operating system|distro|linux|kernel|ubuntu|fedora)\b", ql) and not re.search(r"model|bios|manufacturer|vendor", ql):
        if d.get("os"):
            parts.append(f"You're running {d['os']} (kernel {d['kernel']}, {d['architecture']}).")
        else:
            parts.append(f"OS name {NA}; kernel {d['kernel']} ({d['architecture']}).")
        return " ".join(parts)
    parts.append(f"Your machine is a {model}." if model else f"Laptop model {NA} ({_why(res)}).")
    if d.get("bios_version") and "bios" in ql:
        parts.append(f"BIOS {d['bios_version']}" + (f" ({d['bios_date']})" if d.get("bios_date") else "") + ".")
    if d.get("os"):
        parts.append(f"OS: {d['os']}, kernel {d['kernel']}.")
    return " ".join(parts)


def compose(topic, res, question, upgrade=False):
    if topic == "memory":
        return memory_answer(res, question, upgrade)
    return {"cpu": cpu_answer, "storage": storage_answer, "gpu": gpu_answer,
            "battery": battery_answer, "system": system_answer}[topic](res, question)
