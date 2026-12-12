# Hardware Q&A Assistant for Linux

A local chatbot that answers questions about your laptop's hardware in plain language, using **allow-listed, read-only system tools** instead of letting a model guess.

```
$ python3 -m hwassist
you> Can I add more RAM, and how much?
You have 16 GB in 1 of 2 slots. The board supports up to 64 GB, so you can add a stick of up to 32 GB. Match the existing type (DDR4) and speed. (Max is as reported by firmware; check your spec sheet.)
you> and what about the GPU?
You have 2 graphics devices: Intel Corporation TigerLake-LP GT2 [Iris Xe Graphics]; NVIDIA Corporation GP108M [GeForce MX330].
```

Python 3.8+, **standard library only** (no pip install needed).

## Run it

```bash
python3 -m hwassist                          # interactive, fully offline (rule-based router)
python3 -m hwassist --ask "Is my SSD NVMe?"  # one-shot
python3 -m hwassist --verbose                # also show which tools were called
python3 -m hwassist --llm ollama --model qwen2.5:7b   # local LLM does tool selection + phrasing
python3 -m hwassist --print-sudoers          # enable RAM slot/max info (see Permissions)
python3 -m unittest discover -s tests -v     # 30 tests
```

## How it works

```
question ──► router / local LLM ──► tool name only (no args, no shell strings)
                                          │
                                 tools.call_tool()  ◄── single choke point: unknown tool / any args => rejected
                                          │
                                 safe_exec.Executor  ── fixed argv, shell=False, timeout, scrubbed env
                                 safe_exec.SysReader ── only /proc/meminfo, /etc/os-release, /sys/{dmi,power_supply,drm}
                                          │
                                 parsers.py  raw text ──► structured dict (pure functions, fixture-tested)
                                          │
                       {"status": ok|partial|unavailable, "data": {...}, "notes": [...]}
                                          │
                 answers.py (deterministic)   or   LLM phrasing + grounding check ──► reply
```

| Tool | Sources |
|---|---|
| `get_cpu_info` | `lscpu` |
| `get_memory_info` | `/proc/meminfo`, `dmidecode -t memory` (root) |
| `get_storage_info` | `lsblk -J`, `statvfs("/")` |
| `get_gpu_info` | `lspci -mm`, falls back to `/sys/class/drm` |
| `get_battery_info` | `/sys/class/power_supply/BAT*` |
| `get_system_info` | `/sys/class/dmi/id/*`, `/etc/os-release`, `uname` |

## Design choices (the parts worth discussing)

**Tool calling.** The model never writes a command. It picks a tool *name* from six; tools take **no arguments**, so there is nothing to inject into. `call_tool` rejects unknown names and any arguments. The RAM-upgrade arithmetic (headroom, free slots, largest power-of-two stick) is done in Python and handed to the model as a ready-made field, so the model never does sums.

**Safety.**
- Commands are fixed argv tuples in an allow-list; `shell=False` means `;`, `&&`, `|`, `$()` have no meaning.
- Binaries are resolved from root-owned system dirs, not from `$PATH`.
- 10 s timeout, 2 MB output cap, `LC_ALL=C`, stdin closed.
- Everything is read-only; no tool can change system state.
- File reads go through a path allow-list that also rejects `..`.
- Tool output is passed to the LLM as data in a `tool` message, and the system prompt tells it to ignore instructions found there.

**Permissions.** The assistant never runs as root. Only `dmidecode` (RAM slots and max capacity) needs it, and it is run as `sudo -n <exact path> -t memory`. `--print-sudoers` prints the one-line rule that permits exactly that command line and nothing else:
```
# sudo visudo -f /etc/sudoers.d/hwassist
youruser ALL=(root) NOPASSWD: /usr/sbin/dmidecode -t memory
```
Without the rule, the assistant still works and says "Data unavailable" for slots/max RAM, with the reason. Always-works data (OS-visible RAM, CPU, disks) needs no root.

**Accuracy / "I don't know".**
- Every tool returns `ok`, `partial` or `unavailable` with a reason; answers quote it ("Data unavailable ... 'dmidecode' is not installed") rather than guess.
- Off-topic or unclear questions get a help message and **no commands are run**.
- VM-aware: virtual disks aren't labelled SSD/HDD, and a hypervisor CPU is flagged as virtual.
- LLM mode adds a **grounding check**: every number in the model's answer must appear as a whole token in the tool results. If not, the reply is discarded and the verified rule-based answer is used. If the LLM is down, the assistant falls back to rules rather than failing.

**Portability.** Missing tools (`lspci` absent, no `dmidecode`, no battery on a desktop, no DMI in a VM) degrade to partial/unavailable instead of crashing. GPU falls back from `lspci` to sysfs PCI ids. `lscpu` is parsed as plain `key: value` text (not `--json`) so older util-linux works. `lsblk` handles both boolean and `"0"/"1"` flags.

**Privacy.** Default mode has no network use at all. The optional LLM is Ollama on localhost; a non-local URL is refused unless `--allow-remote` is passed, since hardware inventory would leave the machine.

**Follow-ups.** The router keeps the last topic(s): "and what about the GPU?" switches topic; "how fast is it?" (no topic word) reuses the previous one. In LLM mode the last few turns are passed as history.

## Known limitations (being upfront)

- **Tested with fixtures and on a VM, not on real laptop hardware.** The `dmidecode`, `lspci`, battery and NVMe paths are verified against realistic sample output, not a physical machine. Run it on your laptop and compare against your spec sheet.
- **The Ollama client has only been tested against a scripted fake model**, not a live Ollama server. Rule-based mode is the reliable default.
- The grounding check catches *invented* numbers, not a real number put in the wrong role (e.g. calling the 32 GB max-stick figure the installed amount). That's why the deterministic path exists as the verified fallback.
- "Maximum capacity" is what firmware reports; some vendors under-report it, and the answer says to check the spec sheet.
- Intent routing without an LLM is keyword-based, so unusual phrasing may get the help message.

## Layout

```
hwassist/safe_exec.py   allow-list, executor, sudo handling, path allow-list
hwassist/parsers.py     lscpu / meminfo / dmidecode / lsblk / lspci parsers
hwassist/tools.py       tool registry + upgrade arithmetic
hwassist/router.py      offline intent + follow-up handling
hwassist/answers.py     deterministic answer writers
hwassist/llm.py         Ollama client, tool loop, grounding check
hwassist/assistant.py   conversation state, LLM->rules fallback
tests/                  30 tests (parsers, answers, follow-ups, safety, LLM guardrails)
```
