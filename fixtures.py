"""Fake executor / sysreader + realistic sample outputs (so tests run on any machine)."""
from hwassist.safe_exec import ExecResult

DMIDECODE_1_OF_2 = """# dmidecode 3.3
Getting SMBIOS data from sysfs.
SMBIOS 3.3.0 present.

Handle 0x0010, DMI type 16, 23 bytes
Physical Memory Array
\tLocation: System Board Or Motherboard
\tUse: System Memory
\tError Correction Type: None
\tMaximum Capacity: 64 GB
\tError Information Handle: Not Provided
\tNumber Of Devices: 2

Handle 0x0011, DMI type 17, 40 bytes
Memory Device
\tTotal Width: 64 bits
\tSize: 16 GB
\tForm Factor: SODIMM
\tLocator: DIMM A
\tType: DDR4
\tSpeed: 3200 MT/s
\tManufacturer: Samsung
\tConfigured Memory Speed: 3200 MT/s

Handle 0x0012, DMI type 17, 40 bytes
Memory Device
\tTotal Width: Unknown
\tSize: No Module Installed
\tForm Factor: SODIMM
\tLocator: DIMM B
\tType: Unknown
\tSpeed: Unknown
\tManufacturer: Not Specified
"""

DMIDECODE_SOLDERED = DMIDECODE_1_OF_2.replace("Form Factor: SODIMM\n\tLocator: DIMM A", "Form Factor: Row Of Chips\n\tLocator: DIMM A")

DMIDECODE_FULL = DMIDECODE_1_OF_2.replace("Size: No Module Installed", "Size: 16384 MB").replace(
    "Type: Unknown\n\tSpeed: Unknown\n\tManufacturer: Not Specified", "Type: DDR4\n\tSpeed: 3200 MT/s\n\tManufacturer: Kingston")

LSCPU = """Architecture:                       x86_64
CPU(s):                             8
Thread(s) per core:                 2
Core(s) per socket:                 4
Socket(s):                          1
Vendor ID:                          GenuineIntel
Model name:                         11th Gen Intel(R) Core(TM) i7-1165G7 @ 2.80GHz
CPU max MHz:                        4700.0000
CPU min MHz:                        400.0000
"""

LSBLK = """{"blockdevices":[
 {"name":"nvme0n1","size":512110190592,"type":"disk","rota":false,"tran":"nvme","model":"WDC PC SN530 ","rm":false},
 {"name":"sda","size":1000204886016,"type":"disk","rota":true,"tran":"sata","model":"ST1000LM035","rm":false},
 {"name":"zram0","size":8589934592,"type":"disk","rota":false,"tran":null,"model":null,"rm":false},
 {"name":"loop0","size":65536,"type":"loop","rota":false,"tran":null,"model":null,"rm":false}]}"""

LSBLK_SATA_ONLY = """{"blockdevices":[{"name":"sda","size":256060514304,"type":"disk","rota":"0","tran":"sata","model":"Crucial","rm":"0"}]}"""

LSPCI = '''00:02.0 "VGA compatible controller" "Intel Corporation" "TigerLake-LP GT2 [Iris Xe Graphics]" -r01 "Dell" "Device 0a3b"
00:14.0 "USB controller" "Intel Corporation" "Tiger Lake-LP USB 3.2 Gen 2x1 xHCI Host Controller" -r20 -p30 "Dell" "Device 0a3b"
01:00.0 "3D controller" "NVIDIA Corporation" "GP108M [GeForce MX330]" -ra1 "Dell" "Device 0a3b"
'''

MEMINFO = "MemTotal:       16130000 kB\nMemFree:         2000000 kB\nMemAvailable:    9000000 kB\nSwapTotal:       2097148 kB\n"


class FakeExec:
    """Returns canned output per allow-list key; anything else is unavailable."""

    def __init__(self, outputs=None, reasons=None):
        self.outputs, self.reasons, self.calls = outputs or {}, reasons or {}, []

    def run(self, key):
        self.calls.append(key)
        if key in self.outputs:
            return ExecResult(True, self.outputs[key])
        return ExecResult(False, reason=self.reasons.get(key, f"'{key}' is not installed"))


class FakeSys:
    def __init__(self, files=None):
        self.files = files or {"/proc/meminfo": MEMINFO}

    def read(self, path):
        return self.files.get(path)

    def glob(self, pattern):
        import fnmatch
        return sorted({p.rsplit("/", 1)[0] if p.count("/") > pattern.count("/") else p
                       for p in self.files if fnmatch.fnmatch(p, pattern) or fnmatch.fnmatch(p.rsplit("/", 1)[0], pattern)})

    def driver_name(self, d):
        return None


def laptop(dmi=DMIDECODE_1_OF_2, lsblk=LSBLK):
    return FakeExec({"lscpu": LSCPU, "lsblk": lsblk, "lspci": LSPCI, "dmidecode_memory": dmi}), FakeSys()
