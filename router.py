"""Offline intent router: question text -> list of topics. Handles follow-ups.

This is the deterministic path (no LLM needed) and also the fallback when the LLM is down.
"""
from __future__ import annotations

import re

# (topic, regex). Order matters only for the upgrade special-case below.
_TOPICS = [
    ("memory", r"\b(ram|memory|dimm|sodimm|ddr\d?|slots?)\b"),
    ("cpu", r"\b(cpu|processor|cores?|threads?|clock|ghz|mhz|intel|ryzen)\b"),
    ("storage", r"\b(ssd|nvme|hdd|disks?|storage|drives?|hard ?drive|space|sata)\b"),
    ("gpu", r"\b(gpu|graphics|video ?card|nvidia|radeon|geforce|vga|igpu)\b"),
    ("battery", r"\b(battery|batteries|charge|charging|cycles?)\b"),
    ("system", r"\b(model|manufacturer|vendor|bios|which laptop|what laptop|os|operating system|distro|kernel|linux|ubuntu|fedora)\b"),
]
_UPGRADE = re.compile(r"\b(upgrade|upgradable|upgradeable|add|more|expand|increase|max(imum)?|free|empty|spare|add more)\b", re.I)
_OVERVIEW = re.compile(r"\b(specs?|everything|overview|summary|all (the )?(hardware|info)|full report)\b", re.I)
_FOLLOWUP = re.compile(r"^\s*(and|also|what about|how about|then|so)\b|\b(it|its|that|those|them|same)\b", re.I)

ALL_TOPICS = ["system", "cpu", "memory", "storage", "gpu", "battery"]
HELP = ("I can answer questions about this laptop's CPU, RAM (including upgrade options), storage, GPU, "
        "battery, and model/OS. Try: 'How much RAM do I have?', 'Is my SSD NVMe?', 'and what about the GPU?'.")


class Router:
    def __init__(self):
        self.last: list[str] = []

    def route(self, text: str) -> tuple[list[str], bool]:
        """Return (topics, wants_upgrade). Empty topics means 'I can't tell what you're asking'."""
        t = text.lower()
        if _OVERVIEW.search(t):
            self.last = list(ALL_TOPICS)
            return list(ALL_TOPICS), False
        found = [name for name, rx in _TOPICS if re.search(rx, t)]
        # "Can I add more RAM" -> memory + upgrade intent. "What's my free disk space" is storage, not upgrade.
        wants_upgrade = bool("memory" in found and _UPGRADE.search(t))
        if not found and self.last and _FOLLOWUP.search(t):
            found = list(self.last)  # "and what about its speed?" -> reuse previous topic
            wants_upgrade = bool(_UPGRADE.search(t)) and "memory" in found
        if found:
            self.last = found
        return found, wants_upgrade
