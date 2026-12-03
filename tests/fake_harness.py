"""A fake harness runner, so no test needs a real Claude Code or Codex CLI (ADR-0045)."""
from __future__ import annotations

import json
from typing import Callable, List

from agent_autonomy_metrics.labelers import Completed


class FakeHarness:
    """Stands in for `labelers.subprocess_runner`. Records every call (argv, cwd) and answers like the
    harness named in argv[0] would, with the reply text `reply(argv)` returns."""

    def __init__(self, reply: Callable[[List[str]], str] = lambda argv: "done", returncode: int = 0,
                 usage=None) -> None:
        self.reply, self.returncode = reply, returncode
        self.usage = usage or {"input_tokens": 12, "cache_read_input_tokens": 9000, "cache_creation_input_tokens": 40,
                               "output_tokens": 3}
        self.calls: List[dict] = []

    def __call__(self, argv, cwd, timeout):
        self.calls.append({"argv": list(argv), "cwd": cwd, "timeout": timeout})
        text = self.reply(argv)
        if argv[0] == "claude":
            out = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": text,
                              "usage": self.usage, "total_cost_usd": 0.0021,
                              "modelUsage": {"claude-test-model": {"inputTokens": 12}}})
        else:
            out = "\n".join(json.dumps(e) for e in (
                {"type": "thread.started", "thread_id": "fork-1"},
                {"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": text}},
                {"type": "turn.completed", "usage": {"input_tokens": 9100, "cached_input_tokens": 9000,
                                                     "cache_write_input_tokens": 0, "output_tokens": 3,
                                                     "reasoning_output_tokens": 0}}))
        return Completed(self.returncode, out)


def write_claude_session(projects, session_id, start, texts, cwd="/home/user/src/app", model="claude-test-model",
                         first="Start the task."):
    """A Claude Code transcript under `projects`: a typed (human) prompt `first`, then `texts` as
    alternating agent and user messages, one minute apart, starting with the agent."""
    from datetime import timedelta
    from pathlib import Path

    folder = Path(projects) / "-home-user-src-app"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = lambda i: (start + timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    base = {"sessionId": session_id, "cwd": str(cwd), "entrypoint": "cli"}
    lines = [dict(base, type="user", timestamp=stamp(0), promptSource="typed",
                  message={"role": "user", "content": first})]
    for i, text in enumerate(texts, 1):
        role = "assistant" if i % 2 else "user"
        line = dict(base, type=role, timestamp=stamp(i), message={"role": role, "content": text})
        if role == "assistant":
            line["message"] = {"id": f"m{i}", "role": role, "model": model,
                               "content": [{"type": "text", "text": text}]}
        else:
            line["promptSource"] = "typed"
        lines.append(line)
    (folder / f"{session_id}.jsonl").write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")
