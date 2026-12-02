"""Harness labelers: ask a session's own harness, in a fork of that session, why it stopped (ADR-0045).

Each labeler builds the command line for its harness CLI and reads the
harness's machine-readable output. The flags were checked against the
installed CLIs (Claude Code 2.1.330, codex-cli 0.171.0); see ADR-0045.

- The fork is never saved: Claude Code `--fork-session --no-session-persistence`,
  Codex `exec fork --ephemeral`. The original session is not appended to.
- The prompt is fixed and carries no session text. The harness already holds
  the conversation, and it goes only to the provider that handled the session.
- The harness's stderr and the reply text are never logged or stored; a
  failure is reported by exit status only.

Hermes has no CLI fork: its forks (ACP, gateway API, `/branch`) are saved as
visible sessions, so it has no labeler. T3 Code labels through the Claude Code
or Codex session underneath it, which is the joined Session's primary record.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol

ENV_MARKER = "AAM_LABELER"  # set in every harness run, so a Stop hook that triggers `label` can skip it


@dataclass(frozen=True)
class ResumeTarget:
    """Where a session lives and what ran it: enough for its harness to fork it."""

    session_id: str
    cwd: Path
    model: Optional[str]


@dataclass(frozen=True)
class HarnessReply:
    text: str  # held in memory only, to parse the label
    model: Optional[str]
    input_tokens: Optional[int] = None  # input not read from or written to the cache
    cache_read_tokens: Optional[int] = None
    cache_write_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    cost_usd: Optional[float] = None


class LabelerError(RuntimeError):
    """The harness ran but gave no usable reply. The message never quotes its output."""


class HarnessMissing(LabelerError):
    """The harness CLI is not installed or not on PATH; every later call would fail the same way."""


@dataclass(frozen=True)
class Completed:
    returncode: int
    stdout: str


Runner = Callable[[List[str], Path, int], Completed]


def subprocess_runner(argv: List[str], cwd: Path, timeout: int) -> Completed:
    exe = shutil.which(argv[0])
    if exe is None:
        raise HarnessMissing(f"{argv[0]} is not on PATH")
    if sys.platform == "win32" and exe.lower().endswith((".cmd", ".bat")):
        # cmd.exe would cut the prompt at its first newline and could run text in an argument.
        raise HarnessMissing(f"{argv[0]} is a .cmd shim; label runs on the Linux central host")
    env = dict(os.environ, **{ENV_MARKER: "1"})
    try:
        done = subprocess.run([exe, *argv[1:]], cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise LabelerError(f"{argv[0]} timed out after {timeout}s") from None
    except OSError as exc:  # the type only: the message can name the session's directory
        raise LabelerError(f"{argv[0]} could not start ({type(exc).__name__})") from None
    return Completed(done.returncode, done.stdout.decode("utf-8", errors="replace"))


def _int(value: Any) -> Optional[int]:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return int(value) if ok else None


class ClaudeCodeLabeler:
    harness = "claude_code"
    command = "claude"
    # A measurement must not act. No built-in tools and no MCP servers: allow rules in settings and
    # `.mcp.json` would otherwise still let the fork run commands. Hooks off, so a Stop hook that triggers
    # labeling can't fire inside a labeler run. Changing the tool list costs the prompt-cache match.
    _common = ["--output-format", "json", "--tools", "", "--strict-mcp-config", "--permission-mode", "dontAsk",
               "--max-turns", "1", "--settings", '{"disableAllHooks": true}']

    def resume_argv(self, target: ResumeTarget, prompt: str) -> List[str]:
        argv = [self.command, "-p", f"--resume={target.session_id}", "--fork-session", "--no-session-persistence",
                *self._common]
        if target.model:
            argv.append(f"--model={target.model}")
        return argv + ["--", prompt]

    def fresh_argv(self, model: Optional[str], prompt: str) -> List[str]:
        argv = [self.command, "-p", "--no-session-persistence", *self._common]
        if model:
            argv.append(f"--model={model}")
        return argv + ["--", prompt]

    def parse(self, stdout: str) -> HarnessReply:
        """One JSON result object. Shape checked on Claude Code 2.1.330."""
        try:
            result = json.loads(stdout)
        except ValueError:
            raise LabelerError("claude printed no JSON result") from None
        if not isinstance(result, dict) or result.get("is_error") or not isinstance(result.get("result"), str):
            raise LabelerError("claude returned an error result")
        usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        models = result.get("modelUsage") if isinstance(result.get("modelUsage"), dict) else {}
        cost = result.get("total_cost_usd")
        return HarnessReply(
            text=result["result"], model=next(iter(models), None),
            input_tokens=_int(usage.get("input_tokens")), cache_read_tokens=_int(usage.get("cache_read_input_tokens")),
            cache_write_tokens=_int(usage.get("cache_creation_input_tokens")),
            output_tokens=_int(usage.get("output_tokens")),
            cost_usd=float(cost) if _int(cost) is not None else None)


class CodexLabeler:
    harness = "codex"
    command = "codex"
    # A measurement must not act: read-only sandbox, no approvals, and no user config, so no MCP servers
    # (the sandbox covers shell commands, not MCP tools). Auth still comes from CODEX_HOME.
    _common = ["--ephemeral", "--json", "--skip-git-repo-check", "--ignore-user-config",
               "-c", 'sandbox_mode="read-only"', "-c", 'approval_policy="never"']

    def resume_argv(self, target: ResumeTarget, prompt: str) -> List[str]:
        argv = [self.command, "exec", "fork", *self._common]
        if target.model:
            argv.append(f"--model={target.model}")
        return argv + ["--", target.session_id, prompt]

    def fresh_argv(self, model: Optional[str], prompt: str) -> List[str]:
        argv = [self.command, "exec", *self._common]
        if model:
            argv.append(f"--model={model}")
        return argv + ["--", prompt]

    def parse(self, stdout: str) -> HarnessReply:
        """`--json` prints one event per line: the last completed agent message is the reply, and
        `turn.completed` carries the usage. Shapes checked on codex-cli 0.171.0."""
        text, usage = None, {}
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            item = event.get("item") if isinstance(event.get("item"), dict) else {}
            if event.get("type") == "item.completed" and item.get("type") == "agent_message" \
                    and isinstance(item.get("text"), str):
                text = item["text"]
            elif event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
                usage = event["usage"]
        if text is None:
            raise LabelerError("codex printed no agent message")
        total, cached = _int(usage.get("input_tokens")), _int(usage.get("cached_input_tokens"))
        return HarnessReply(text=text, model=None,
                            input_tokens=None if total is None else total - (cached or 0),  # Codex counts cached in
                            cache_read_tokens=cached, cache_write_tokens=_int(usage.get("cache_write_input_tokens")),
                            output_tokens=_int(usage.get("output_tokens")))


class Labeler(Protocol):
    harness: str
    command: str

    def resume_argv(self, target: ResumeTarget, prompt: str) -> List[str]: ...

    def fresh_argv(self, model: Optional[str], prompt: str) -> List[str]: ...

    def parse(self, stdout: str) -> HarnessReply: ...


LABELERS: Dict[str, Labeler] = {"claude_code": ClaudeCodeLabeler(), "codex": CodexLabeler()}


def ask(labeler: Labeler, argv: List[str], cwd: Path, runner: Runner, timeout: int) -> HarnessReply:
    done = runner(argv, cwd, timeout)
    if done.returncode != 0:
        raise LabelerError(f"{labeler.command} exited with status {done.returncode}")
    return labeler.parse(done.stdout)
