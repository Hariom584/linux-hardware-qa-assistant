"""The ONLY place that touches the system.

Safety model
------------
* The LLM / router never produces a command string. It can only name a key from COMMANDS
  (or call a tool that uses one). Unknown key -> PermissionError.
* Every command is a fixed argv tuple. No user or model text is ever appended to it.
* Executed with shell=False (no /bin/sh, so no ';', '&&', '|', '$()' tricks), stdin closed,
  a timeout, an output cap, and a scrubbed environment (LC_ALL=C so parsing is stable).
* Binaries are resolved from a short list of root-owned system directories, never from the
  caller's $PATH, so a planted ./lscpu cannot hijack us.
* Files are read through SysReader, which only allows a few /proc and /sys prefixes.
* Root: the assistant itself never runs as root. Only the single command that needs it
  (dmidecode) is run as `sudo -n <exact path> <exact args>`, which a sudoers rule limits to
  exactly that command line. If the rule is missing we report "unavailable", we do not guess.
"""
from __future__ import annotations

import glob as _glob
import os
import subprocess
from dataclasses import dataclass

TRUSTED_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/usr/local/bin", "/usr/local/sbin")
SAFE_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"}
TIMEOUT_S = 10
MAX_OUTPUT = 2_000_000


@dataclass(frozen=True)
class Cmd:
    argv: tuple  # argv[0] is a bare binary name; resolved against TRUSTED_DIRS
    needs_root: bool = False


# Read-only inspection commands. Nothing here can change system state.
COMMANDS = {
    "lscpu": Cmd(("lscpu",)),
    "lsblk": Cmd(("lsblk", "-J", "-b", "-d", "-o", "NAME,SIZE,TYPE,ROTA,TRAN,MODEL,RM")),
    "lspci": Cmd(("lspci", "-mm")),
    "dmidecode_memory": Cmd(("dmidecode", "-t", "memory"), needs_root=True),
}


@dataclass
class ExecResult:
    ok: bool
    stdout: str = ""
    reason: str = ""  # human-readable reason when ok is False


def resolve_binary(name: str):
    for d in TRUSTED_DIRS:
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return os.path.realpath(p)
    return None


def sudoers_line(user: str) -> str:
    """The exact sudoers line that grants the one privileged command, nothing else."""
    exe = resolve_binary("dmidecode") or "/usr/sbin/dmidecode"
    args = " ".join(COMMANDS["dmidecode_memory"].argv[1:])
    return f"{user} ALL=(root) NOPASSWD: {exe} {args}"


class Executor:
    def run(self, key: str) -> ExecResult:
        cmd = COMMANDS.get(key)
        if cmd is None:
            raise PermissionError(f"command '{key}' is not in the allow-list")
        name = cmd.argv[0]
        exe = resolve_binary(name)
        if exe is None:
            return ExecResult(False, reason=f"'{name}' is not installed")
        argv = [exe, *cmd.argv[1:]]
        if cmd.needs_root and os.geteuid() != 0:
            sudo = resolve_binary("sudo")
            if sudo is None:
                return ExecResult(False, reason=f"'{name}' needs root and sudo is not available")
            argv = [sudo, "-n", "--", *argv]
        try:
            p = subprocess.run(
                argv, shell=False, stdin=subprocess.DEVNULL, capture_output=True,
                timeout=TIMEOUT_S, env=SAFE_ENV, text=True, errors="replace",
            )
        except subprocess.TimeoutExpired:
            return ExecResult(False, reason=f"'{name}' timed out")
        except OSError as e:
            return ExecResult(False, reason=f"could not run '{name}': {e.strerror}")
        if p.returncode != 0:
            if cmd.needs_root and os.geteuid() != 0:
                return ExecResult(False, reason=(
                    f"'{name}' needs root; no passwordless sudo rule is set up "
                    "(run with --print-sudoers to see the one-line rule)"))
            return ExecResult(False, reason=f"'{name}' failed (exit {p.returncode})")
        return ExecResult(True, stdout=p.stdout[:MAX_OUTPUT])


class SysReader:
    """Read-only access to a few /proc and /sys locations."""

    ALLOWED = (
        "/proc/meminfo", "/etc/os-release",
        "/sys/class/dmi/id/", "/sys/class/power_supply/", "/sys/class/drm/",
    )

    def _check(self, path: str) -> str:
        p = os.path.normpath(path)
        if ".." in path.split("/") or not any(p == a.rstrip("/") or p.startswith(a) for a in self.ALLOWED):
            raise PermissionError(f"path '{path}' is not in the allow-list")
        return p

    def read(self, path: str):
        p = self._check(path)
        try:
            with open(p, "r", errors="replace") as f:
                return f.read(100_000).strip()
        except OSError:
            return None

    def glob(self, pattern: str):
        self._check(pattern.split("*")[0].split("[")[0] or "/")
        return sorted(_glob.glob(pattern))

    def driver_name(self, device_dir: str):
        p = self._check(device_dir)
        try:
            return os.path.basename(os.readlink(os.path.join(p, "driver")))
        except OSError:
            return None
