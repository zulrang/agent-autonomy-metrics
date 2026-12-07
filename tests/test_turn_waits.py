"""Per-turn inference and tool waits in each source (ADR-0046, docs/extraction.md).

Each scenario is a fixed script of lines whose gaps Hypothesis draws, so the expected waits are
plain sums of gaps and hold for every timing.
"""
import itertools
import json
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.collect import CollectContext
from agent_autonomy_metrics.sources import claude_code, codex, hermes
from tests.helpers import FIXED_SALT, TempDirTestCase

BASE = datetime(2026, 11, 20, 9, tzinfo=timezone.utc)
gaps = st.lists(st.integers(0, 300), min_size=10, max_size=10)


def cumulative(values):
    return list(itertools.accumulate(values))


def stamp(seconds):
    return (BASE + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def waits_of(turn):
    return turn.waits.inference_seconds, turn.waits.tool_seconds


class ClaudeCodeWaitsTest(TempDirTestCase):
    def line(self, kind, seconds, content, **extra):
        line = {"type": kind, "timestamp": stamp(seconds), "sessionId": "s-w", "entrypoint": "cli",
                "uuid": f"u{seconds}-{kind}-{len(content)}", "message": {"role": kind, "content": content}}
        if kind == "assistant":
            line["message"]["id"] = f"m{seconds}-{len(content)}-{extra.pop('mid', '')}"
        line.update(extra)
        return line

    def read(self, lines):
        path = self.tmp / "s-w.jsonl"
        path.write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")
        return claude_code.read_transcript(path, FIXED_SALT)

    def use(self, seconds, tool_id, name="Bash", mid=""):
        return self.line("assistant", seconds, [{"type": "tool_use", "id": tool_id, "name": name, "input": {}}],
                         mid=mid or tool_id)

    def result(self, seconds, tool_id, **extra):
        return self.line("user", seconds, [{"type": "tool_result", "tool_use_id": tool_id, "content": "ok"}], **extra)

    @given(gaps)
    def test_overlapping_calls_count_once_and_delegation_and_human_decisions_are_excluded(self, steps):
        t = cumulative(steps)
        session = self.read([
            self.line("user", 0, "go", promptSource="typed"),
            self.use(t[0], "a"), self.use(t[1], "b"),
            self.result(t[2], "a", permissionDecision={"decision": "allow", "source": "config"}),
            self.result(t[3], "b"),
            self.line("assistant", t[4], [{"type": "text", "text": "working"}]),
            self.use(t[5], "c", name="Agent"), self.result(t[6], "c"),
            self.use(t[7], "d"),
            self.result(t[8], "d", permissionDecision={"decision": "allow", "source": "user_temporary"}),
            self.line("assistant", t[9], [{"type": "text", "text": "done"}]),
        ])
        [turn] = session.turns
        inference = t[0] + (t[4] - t[3]) + (t[5] - t[4]) + (t[7] - t[6]) + (t[9] - t[8])
        self.assertEqual((inference, t[3] - t[0]), waits_of(turn))

    @given(st.integers(0, 600), st.integers(0, 600))
    def test_a_structured_ask_ends_the_turn_and_its_wait_is_nobody_s(self, before, waited):
        question = [{"question": "Which?", "options": [{"label": "A"}]}]
        session = self.read([
            self.line("user", 0, "go", promptSource="typed"),
            self.line("assistant", before, [{"type": "tool_use", "id": "q", "name": "AskUserQuestion",
                                             "input": {"questions": question}}]),
            self.result(before + waited, "q"),
            self.line("assistant", before + waited + 5, [{"type": "text", "text": "ok"}]),
        ])
        first, second = session.turns
        self.assertEqual((before, 0), waits_of(first))
        self.assertEqual((5, 0), waits_of(second))

    def test_a_call_that_never_returns_adds_nothing(self):
        session = self.read([
            self.line("user", 0, "go", promptSource="typed"),
            self.use(10, "a"),
            self.line("assistant", 600, [{"type": "text", "text": "the process restarted"}]),
        ])
        [turn] = session.turns
        self.assertEqual((10, 0), waits_of(turn))

    @given(st.integers(0, 300), st.integers(1, 100000), st.integers(0, 300))
    def test_idle_after_a_finished_reply_is_not_inference_until_the_notification_arrives(self, first, idle, reply):
        def stopped(seconds, block, reason, message_id):
            line = self.line("assistant", seconds, [block])
            line["message"].update(id=message_id, stop_reason=reason)
            return line
        notified = first + 2 + idle
        lines = [
            self.line("user", 0, "go", promptSource="typed"),
            stopped(first, {"type": "thinking", "thinking": "x"}, "end_turn", "r1"),
            stopped(first + 2, {"type": "text", "text": "started it in the background"}, "end_turn", "r1"),
            {"type": "attachment", "timestamp": stamp(notified), "sessionId": "s-w", "attachment": {"type": "task"}},
            stopped(notified + reply, {"type": "text", "text": "it finished"}, "end_turn", "r2"),
        ]
        [turn] = self.read(lines).turns
        self.assertEqual((first + 2 + reply, 0), waits_of(turn))

    def test_an_attachment_in_the_middle_of_inference_changes_nothing(self):
        lines = [
            self.line("user", 0, "go", promptSource="typed"),
            {"type": "attachment", "timestamp": stamp(5), "sessionId": "s-w", "attachment": {"type": "task"}},
            self.line("assistant", 20, [{"type": "text", "text": "hi"}]),
        ]
        [turn] = self.read(lines).turns
        self.assertEqual((20, 0), waits_of(turn))


class CodexWaitsTest(TempDirTestCase):
    def line(self, seconds, kind, payload):
        return {"timestamp": stamp(seconds), "type": kind, "payload": payload}

    def call(self, seconds, call_id, name="shell"):
        return self.line(seconds, "response_item", {"type": "function_call", "name": name, "call_id": call_id,
                                                    "arguments": "{}"})

    def output(self, seconds, call_id):
        return self.line(seconds, "response_item", {"type": "function_call_output", "call_id": call_id,
                                                    "output": "ok"})

    def read(self, lines):
        path = self.tmp / "rollout-2026-11-20T09-00-00-0190aaaa-0000-7000-8000-0000000000aa.jsonl"
        path.write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")
        return codex.read_rollout(path, FIXED_SALT)

    @given(gaps)
    def test_tool_and_inference_waits_with_a_spawned_agent_excluded(self, steps):
        t = cumulative(steps)
        epoch = int(BASE.timestamp())
        session = self.read([
            self.line(0, "session_meta", {"id": "0190aaaa-0000-7000-8000-0000000000aa", "source": "cli"}),
            self.line(0, "event_msg", {"type": "turn_started", "turn_id": "p", "started_at": epoch}),
            self.line(0, "event_msg", {"type": "user_message", "message": "go"}),
            self.call(t[0], "c1"), self.call(t[1], "c2"),
            self.output(t[2], "c1"), self.output(t[3], "c2"),
            self.line(t[4], "response_item", {"type": "reasoning", "summary": []}),
            self.call(t[5], "c3", name="spawn_agent"), self.output(t[6], "c3"),
            self.line(t[7], "response_item", {"type": "message", "role": "assistant",
                                              "content": [{"type": "output_text", "text": "done"}]}),
            self.line(t[8], "event_msg", {"type": "turn_complete", "turn_id": "p", "started_at": epoch,
                                          "completed_at": epoch + t[8]}),
        ])
        [turn] = session.turns
        inference = t[0] + (t[4] - t[3]) + (t[5] - t[4]) + (t[7] - t[6])
        self.assertEqual((inference, t[3] - t[0]), waits_of(turn))

    @given(st.integers(0, 300), st.integers(1, 300))
    def test_a_turn_recorded_as_ending_before_its_last_event_still_holds_its_waits(self, run, cut):
        epoch = int(BASE.timestamp())
        session = self.read([
            self.line(0, "session_meta", {"id": "0190aaaa-0000-7000-8000-0000000000aa", "source": "cli"}),
            self.line(0, "event_msg", {"type": "turn_started", "turn_id": "p", "started_at": epoch}),
            self.line(0, "event_msg", {"type": "user_message", "message": "go"}),
            self.call(5, "c1"), self.output(5 + run, "c1"),
            self.line(5 + run, "event_msg", {"type": "turn_complete", "turn_id": "p", "started_at": epoch,
                                             "completed_at": epoch + max(0, 5 + run - cut)}),
        ])
        [turn] = session.turns
        self.assertLessEqual(sum(waits_of(turn)), (turn.ended_at - turn.started_at).total_seconds())


class HermesWaitsTest(TempDirTestCase):
    def build(self, rows):
        path = self.tmp / "state.db"
        path.unlink(missing_ok=True)  # one database per generated example
        conn = sqlite3.connect(str(path))
        try:
            conn.executescript(
                "CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, started_at REAL, ended_at REAL);"
                "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, "
                "content TEXT, tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL);")
            start = BASE.timestamp()
            conn.execute("INSERT INTO sessions VALUES ('h-w', 'cli', ?, ?)", (start, start + rows[-1][0]))
            conn.executemany(
                "INSERT INTO messages (session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp) "
                "VALUES ('h-w', ?, ?, ?, ?, ?, ?)",
                [(role, content, call_id, calls, None, start + seconds)
                 for seconds, role, content, call_id, calls in rows])
            conn.commit()
        finally:
            conn.close()
        config = self.make_config(sources=[{"kind": "hermes", "label": "default", "path": str(path)}])
        ctx = CollectContext(datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 11, 29, tzinfo=timezone.utc),
                             FIXED_SALT, config.host_label, config.sqlite)
        [session] = hermes.read(config.sources[0], ctx).sessions
        return session

    @staticmethod
    def calls(*named):
        return json.dumps([{"id": call_id, "function": {"name": name, "arguments": "{}"}} for call_id, name in named])

    @given(gaps)
    def test_overlapping_calls_count_once_and_delegation_and_human_approvals_are_excluded(self, steps):
        t = cumulative(steps)
        approved = "Command required approval (dangerous) and was approved by the user"
        session = self.build([
            (0, "user", "go", None, None),
            (t[0], "assistant", "", None, self.calls(("a", "terminal"), ("b", "terminal"))),
            (t[1], "tool", "ok", "a", None),
            (t[2], "tool", "ok", "b", None),
            (t[3], "assistant", "", None, self.calls(("c", "delegate_task"))),
            (t[4], "tool", "ok", "c", None),
            (t[5], "assistant", "", None, self.calls(("d", "terminal"))),
            (t[6], "tool", approved, "d", None),
            (t[7], "assistant", "done", None, None),
        ])
        [turn] = session.turns
        inference = t[0] + (t[3] - t[2]) + (t[5] - t[4]) + (t[7] - t[6])
        self.assertEqual((inference, t[2] - t[0]), waits_of(turn))


    @given(st.integers(0, 300), st.integers(0, 900), st.sampled_from([
        "Command required approval (x) and was approved by the user",
        "BLOCKED: User denied this command.",
        "BLOCKED: Command timed out without user response. Silence is not consent."]))
    def test_a_call_a_person_held_at_an_approval_prompt_adds_no_tool_wait(self, before, held, text):
        session = self.build([
            (0, "user", "go", None, None),
            (before, "assistant", "", None, self.calls(("a", "terminal"))),
            (before + held, "tool", text, "a", None),
            (before + held + 2, "assistant", "done", None, None),
        ])
        [turn] = session.turns
        self.assertEqual((before + 2, 0), waits_of(turn))

    @given(st.integers(0, 300), st.integers(0, 900))
    def test_a_call_a_rule_approved_counts_as_tool_time(self, before, run):
        text = "Command was flagged (x) and auto-approved by the command_allowlist entry."
        session = self.build([
            (0, "user", "go", None, None),
            (before, "assistant", "", None, self.calls(("a", "terminal"))),
            (before + run, "tool", text, "a", None),
        ])
        [turn] = session.turns
        self.assertEqual((before, run), waits_of(turn))

    @given(st.integers(0, 300), st.integers(1, 3_000_000), st.integers(0, 300))
    def test_deliveries_appended_long_after_a_finished_reply_are_not_inference(self, reply, delay, again):
        session = self.build([
            (0, "user", "go", None, None),
            (reply, "assistant", "done", None, None),
            (reply + delay, "assistant", "a cron delivery", None, None),
            (reply + delay + again, "assistant", "another delivery", None, None),
        ])
        [turn] = session.turns
        self.assertEqual((reply, 0), waits_of(turn))

    @given(st.integers(0, 300), st.integers(1, 100000), st.integers(0, 300))
    def test_a_steer_after_a_finished_reply_starts_inference_again(self, reply, idle, answer):
        steer = reply + idle
        session = self.build([
            (0, "user", "go", None, None),
            (reply, "assistant", "done", None, None),
            (steer, "user", "also this", None, None),
            (steer + answer, "assistant", "ok", None, None),
        ])
        # the steer is a follow-up turn here when no display kind marks it, so it starts its own turn
        self.assertEqual(reply + answer, sum(waits_of(t)[0] for t in session.turns))


if __name__ == "__main__":
    unittest.main()
