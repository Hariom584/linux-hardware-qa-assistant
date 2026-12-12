import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import fixtures as fx  # noqa: E402
from hwassist.assistant import Assistant  # noqa: E402
from hwassist.llm import OllamaClient, ungrounded_numbers  # noqa: E402
from hwassist.parsers import parse_dmidecode_memory, parse_lsblk, parse_lscpu, parse_lspci_gpus  # noqa: E402
from hwassist.safe_exec import COMMANDS, Executor, SysReader, sudoers_line  # noqa: E402
from hwassist.tools import call_tool, tool_schemas  # noqa: E402


def bot(**kw):
    ex, sy = fx.laptop(**kw)
    return Assistant(ex, sy), ex


class ParserTests(unittest.TestCase):
    def test_dmidecode(self):
        p = parse_dmidecode_memory(fx.DMIDECODE_1_OF_2)
        self.assertEqual(p["arrays"][0]["max_capacity_bytes"], 64 << 30)
        self.assertEqual(len(p["devices"]), 2)
        self.assertTrue(p["devices"][0]["installed"])
        self.assertEqual(p["devices"][0]["size_bytes"], 16 << 30)
        self.assertEqual(p["devices"][0]["speed_mts"], 3200)
        self.assertFalse(p["devices"][1]["installed"])
        self.assertIsNone(p["devices"][1]["type"])  # "Unknown" -> None, not the string

    def test_dmidecode_mb_units(self):
        p = parse_dmidecode_memory(fx.DMIDECODE_FULL)
        self.assertEqual(p["devices"][1]["size_bytes"], 16 << 30)

    def test_lscpu(self):
        c = parse_lscpu(fx.LSCPU)
        self.assertEqual((c["physical_cores"], c["logical_cpus"], c["max_mhz"]), (4, 8, 4700))

    def test_lsblk_filters_and_kinds(self):
        d = {x["name"]: x for x in parse_lsblk(fx.LSBLK)}
        self.assertEqual(set(d), {"nvme0n1", "sda"})  # zram + loop dropped
        self.assertEqual(d["nvme0n1"]["kind"], "nvme")
        self.assertEqual(d["sda"]["kind"], "hdd")
        self.assertEqual(parse_lsblk(fx.LSBLK_SATA_ONLY)[0]["kind"], "ssd")  # rota given as string "0"

    def test_lspci_gpus(self):
        g = parse_lspci_gpus(fx.LSPCI)
        self.assertEqual(len(g), 2)  # USB controller excluded
        self.assertIn("NVIDIA", g[1]["vendor"])


class AnswerTests(unittest.TestCase):
    def test_assignment_example_ram_upgrade(self):
        a, _ = bot()
        out = a.ask("Can I add more RAM, and how much?")
        self.assertIn("16 GB in 1 of 2 slots", out)
        self.assertIn("up to 64 GB", out)
        self.assertIn("stick of up to 32 GB", out)  # 64-16=48 headroom -> largest power-of-two stick = 32

    def test_ram_plain(self):
        a, _ = bot()
        out = a.ask("How much RAM do I have?")
        self.assertIn("16 GB of RAM in 1 of 2 slots", out)
        self.assertIn("DDR4", out)

    def test_all_slots_full(self):
        a, _ = bot(dmi=fx.DMIDECODE_FULL)
        out = a.ask("can I upgrade my ram")
        self.assertIn("all slots are full", out)

    def test_soldered(self):
        a, _ = bot(dmi=fx.DMIDECODE_SOLDERED)
        self.assertIn("soldered", a.ask("can I upgrade my memory").lower())

    def test_nvme_yes_and_no(self):
        a, _ = bot()
        self.assertTrue(a.ask("Is my SSD NVMe?").startswith("Yes"))
        b, _ = bot(lsblk=fx.LSBLK_SATA_ONLY)
        self.assertTrue(b.ask("Is my SSD NVMe?").startswith("No"))

    def test_vm_disks_not_labelled_hdd(self):
        ex = fx.FakeExec({"lscpu": fx.LSCPU + "Hypervisor vendor:                  Microsoft\n", "lsblk": fx.LSBLK_SATA_ONLY})
        out = Assistant(ex, fx.FakeSys()).ask("what disk do I have")
        self.assertIn("virtual disk", out)
        self.assertNotIn("hard disk (HDD)", out)
        self.assertNotIn(" SSD (", out)

    def test_followup_gpu(self):
        a, ex = bot()
        a.ask("How much RAM do I have?")
        out = a.ask("and what about the GPU?")
        self.assertIn("NVIDIA", out)
        self.assertIn("Intel", out)

    def test_followup_pronoun_reuses_topic(self):
        a, _ = bot()
        a.ask("What CPU do I have?")
        out = a.ask("how fast is it?")  # no topic word; refers back to the CPU
        self.assertIn("i7-1165G7", out)

    def test_cpu(self):
        a, _ = bot()
        out = a.ask("what processor is this")
        self.assertIn("4 cores", out)
        self.assertIn("8 threads", out)
        self.assertIn("4.7 GHz", out)

    def test_unavailable_not_guessed(self):
        ex = fx.FakeExec({}, {"dmidecode_memory": "'dmidecode' needs root"})
        a = Assistant(ex, fx.FakeSys())
        out = a.ask("Can I add more RAM?")
        self.assertIn("Data unavailable", out)
        self.assertNotIn("32 GB", out)
        self.assertIn("needs root", out)

    def test_no_battery_says_so(self):
        a, _ = bot()
        self.assertIn("Data unavailable", a.ask("how is my battery"))

    def test_off_topic_gets_help_not_a_guess(self):
        a, ex = bot()
        out = a.ask("what's the weather in Paris")
        self.assertIn("I can answer questions about", out)
        self.assertEqual(ex.calls, [])  # no system commands run for a question we don't understand


class SafetyTests(unittest.TestCase):
    def test_allow_list_is_fixed_argv_without_shell_metachars(self):
        for key, cmd in COMMANDS.items():
            for part in cmd.argv:
                self.assertNotRegex(part, r"[;&|$`<>\\\n ]", key)

    def test_unknown_command_rejected(self):
        with self.assertRaises(PermissionError):
            Executor().run("dmidecode; rm -rf /")
        with self.assertRaises(PermissionError):
            Executor().run("rm")

    def test_only_dmidecode_needs_root(self):
        self.assertEqual([k for k, c in COMMANDS.items() if c.needs_root], ["dmidecode_memory"])

    def test_sysreader_allow_list(self):
        r = SysReader()
        for bad in ("/etc/shadow", "/etc/passwd", "/proc/meminfo/../../etc/shadow", "/sys/class/dmi/id/../../../../etc/shadow",
                    "/root/.ssh/id_rsa"):
            with self.assertRaises(PermissionError, msg=bad):
                r.read(bad)
        self.assertIsNotNone(r.read("/proc/meminfo"))

    def test_tools_reject_unknown_name_and_arguments(self):
        ex, sy = fx.laptop()
        self.assertEqual(call_tool("run_shell", {"cmd": "id"}, ex, sy)["status"], "error")
        self.assertEqual(call_tool("get_cpu_info", {"flags": "-x"}, ex, sy)["status"], "error")
        self.assertEqual(ex.calls, [])

    def test_sudoers_line_is_exact_single_command(self):
        line = sudoers_line("alice")
        self.assertRegex(line, r"^alice ALL=\(root\) NOPASSWD: /\S*dmidecode -t memory$")

    def test_schemas_take_no_parameters(self):
        for s in tool_schemas():
            self.assertEqual(s["function"]["parameters"]["properties"], {})


class FakeLLM:
    """Scripted model: first asks for a tool, then returns `final`."""

    def __init__(self, final, tool="get_memory_info", args=None):
        self.final, self.tool, self.args, self.n = final, tool, args or {}, 0

    def chat(self, messages, tools):
        self.n += 1
        if self.n == 1:
            return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": self.tool, "arguments": self.args}}]}
        return {"role": "assistant", "content": self.final}


class LLMTests(unittest.TestCase):
    def test_grounded_answer_is_used(self):
        ex, sy = fx.laptop()
        a = Assistant(ex, sy, llm=FakeLLM("You have 16 GB installed in 1 of 2 slots; max is 64 GB."))
        self.assertEqual(a.ask("ram?"), "You have 16 GB installed in 1 of 2 slots; max is 64 GB.")
        self.assertEqual(a.trace, ["get_memory_info"])

    def test_hallucinated_number_falls_back_to_verified_answer(self):
        ex, sy = fx.laptop()
        a = Assistant(ex, sy, llm=FakeLLM("You have 24 GB of RAM in 4 slots."))
        out = a.ask("How much RAM do I have?")
        self.assertIn("16 GB of RAM in 1 of 2 slots", out)
        self.assertTrue(any("grounding" in t for t in a.trace))

    def test_model_cannot_run_arbitrary_tool(self):
        ex, sy = fx.laptop()
        a = Assistant(ex, sy, llm=FakeLLM("done", tool="run_shell", args={"cmd": "rm -rf /"}))
        a.ask("How much RAM do I have?")
        self.assertEqual(ex.calls, [])  # the invented tool was rejected before anything ran

    def test_llm_down_falls_back_to_rules(self):
        class Down:
            def chat(self, *a):
                raise ConnectionRefusedError

        ex, sy = fx.laptop()
        a = Assistant(ex, sy, llm=Down())
        self.assertIn("16 GB", a.ask("How much RAM do I have?"))

    def test_remote_endpoint_refused_by_default(self):
        with self.assertRaises(ValueError):
            OllamaClient(url="https://api.example.com")
        OllamaClient(url="http://localhost:11434")
        OllamaClient(url="https://api.example.com", allow_remote=True)

    def test_grounding_helper(self):
        facts = json.dumps({"a": "16 GB", "slots": 2})
        self.assertEqual(ungrounded_numbers("16 GB in 2 slots", facts), [])
        self.assertEqual(ungrounded_numbers("64 GB", facts), ["64"])


if __name__ == "__main__":
    unittest.main()
