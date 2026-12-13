"""Command-line chat interface."""
from __future__ import annotations

import argparse
import getpass
import sys

from .assistant import Assistant
from .llm import OllamaClient
from .safe_exec import sudoers_line


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="hwassist", description="Ask questions about this Linux laptop's hardware.")
    p.add_argument("--ask", metavar="QUESTION", help="answer one question and exit")
    p.add_argument("--llm", choices=["none", "ollama"], default="none",
                   help="use a local LLM for tool selection and phrasing (default: none = rule-based, fully offline)")
    p.add_argument("--model", default="qwen2.5:7b", help="Ollama model name")
    p.add_argument("--ollama-url", default="http://localhost:11434")
    p.add_argument("--allow-remote", action="store_true", help="allow a non-localhost LLM endpoint (data leaves this machine)")
    p.add_argument("--verbose", action="store_true", help="show which tools were called")
    p.add_argument("--print-sudoers", action="store_true", help="print the one sudoers line that enables RAM-slot info, then exit")
    a = p.parse_args(argv)

    if a.print_sudoers:
        print(f"# Save with: sudo visudo -f /etc/sudoers.d/hwassist\n{sudoers_line(getpass.getuser())}")
        return 0

    llm = None
    if a.llm == "ollama":
        try:
            llm = OllamaClient(a.model, a.ollama_url, a.allow_remote)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2

    bot = Assistant(llm=llm)

    def respond(q):
        print(bot.ask(q))
        if a.verbose and bot.trace:
            print(f"  [tools: {', '.join(bot.trace)}]")

    if a.ask:
        respond(a.ask)
        return 0

    print("Hardware assistant (type 'quit' to exit). Ask about CPU, RAM, storage, GPU, battery, model/OS.")
    while True:
        try:
            q = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if q.lower() in {"quit", "exit", "q"}:
            return 0
        if q:
            respond(q)
