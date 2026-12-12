"""Ties router / tools / answers / optional LLM together and keeps conversation state."""
from __future__ import annotations

from .answers import compose
from .llm import run_llm_turn
from .router import HELP, Router
from .safe_exec import Executor, SysReader
from .tools import call_tool

TOPIC_TOOL = {"cpu": "get_cpu_info", "memory": "get_memory_info", "storage": "get_storage_info",
              "gpu": "get_gpu_info", "battery": "get_battery_info", "system": "get_system_info"}


class Assistant:
    def __init__(self, executor=None, sysreader=None, llm=None):
        self.ex = executor or Executor()
        self.sysr = sysreader or SysReader()
        self.llm = llm
        self.router = Router()
        self.history = []  # last few turns, for LLM follow-ups
        self.trace = []    # tool names used in the last answer (shown with --verbose)

    def ask(self, question: str) -> str:
        self.trace = []
        if self.llm is not None:
            try:
                answer, called, _ = run_llm_turn(self.llm, self.history[-6:], question, self.ex, self.sysr)
            except Exception as e:  # network down, bad JSON, ... -> fall back, never crash
                answer, called = None, []
                self.trace.append(f"(LLM unavailable: {type(e).__name__}; using rule-based answers)")
            if answer is not None:
                self.trace += called
                self._remember(question, answer)
                return answer
            if called:
                self.trace.append("(LLM answer failed the grounding check; using verified answer)")
        answer = self._rule_answer(question)
        self._remember(question, answer)
        return answer

    def _rule_answer(self, question: str) -> str:
        topics, upgrade = self.router.route(question)
        if not topics:
            return HELP
        out = []
        for t in topics:
            name = TOPIC_TOOL[t]
            self.trace.append(name)
            out.append(compose(t, call_tool(name, {}, self.ex, self.sysr), question, upgrade))
        return "\n".join(out)

    def _remember(self, q, a):
        self.history += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
