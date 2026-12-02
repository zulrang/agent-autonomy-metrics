import unittest
from datetime import datetime, timedelta, timezone

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.labeling import EVAL_SET, load_eval_set
from agent_autonomy_metrics.stop_reasons import (
    AGENT_CHARS,
    AGENT_MESSAGES,
    SessionRow,
    Speaker,
    StopContext,
    StopReason,
    Utterance,
    parse_reply,
    prompt_messages,
    stop_context,
    tree_stops,
)

UTTERANCES = st.lists(st.builds(Utterance, st.sampled_from(list(Speaker)), st.text(max_size=40)), max_size=10)


class ParseReplyTest(unittest.TestCase):
    @given(st.sampled_from(list(StopReason)), st.sampled_from(["", " ", "\n", "  \n"]),
           st.sampled_from(["", "`", "'", '"']), st.sampled_from(["", "."]), st.booleans(),
           st.sampled_from(["", "<think>maybe done, maybe not</think>", "<think>\n\n</think>\n", "Label: "]))
    def test_a_reply_that_is_one_label_parses_to_it(self, reason, space, quote, period, upper, prefix):
        label = reason.value.upper() if upper else reason.value
        self.assertIs(reason, parse_reply(f"{prefix}{space}{quote}{label}{quote}{period}{space}"))

    @given(st.text(max_size=30))
    def test_anything_else_is_invalid(self, reply):
        normalized = reply.strip().lower()
        if normalized.startswith("label:"):
            normalized = normalized[len("label:"):]
        normalized = normalized.strip().strip("`'\".").strip()
        if "<think>" in reply.lower() or normalized in {r.value for r in StopReason}:
            return
        self.assertIsNone(parse_reply(reply))

    def test_two_labels_or_a_sentence_are_invalid(self):
        for reply in ("done or gave_up", "The agent is done.", "blocked", "blocked on human", "<think>done"):
            self.assertIsNone(parse_reply(reply), reply)


class StopContextTest(unittest.TestCase):
    @given(UTTERANCES)
    def test_the_stop_is_the_last_agent_message_with_text(self, utterances):
        context = stop_context(utterances)
        spoken = [u for u in utterances if u.text.strip()]
        agent = [i for i, u in enumerate(spoken) if u.speaker is Speaker.AGENT]
        if not agent:
            self.assertIsNone(context)
            return
        expected = [spoken[i].text.strip()[-AGENT_CHARS:] for i in agent][-AGENT_MESSAGES:]
        self.assertEqual(tuple(expected), context.agent_messages)
        after = spoken[agent[-1] + 1:]
        self.assertEqual(after[0].text.strip() if after else None, context.user_reply)

    @given(st.lists(st.text(min_size=1), min_size=0, max_size=6).filter(lambda m: not 1 <= len(m) <= 3))
    def test_a_context_holds_one_to_three_agent_messages(self, messages):
        with self.assertRaises(ValueError):
            StopContext(tuple(messages), None)

    @given(st.lists(st.text(min_size=1, max_size=20), min_size=1, max_size=3), st.none() | st.text(max_size=20))
    def test_the_prompt_carries_every_message_and_the_reply_slot(self, messages, reply):
        [system, user] = prompt_messages(StopContext(tuple(messages), reply))
        self.assertEqual(("system", "user"), (system["role"], user["role"]))
        for label in StopReason:
            self.assertIn(label.value, system["content"])
        for text in messages:
            self.assertIn(text, user["content"])
        self.assertIn("(none)" if reply is None else reply, user["content"])


def _at(hours):
    return datetime(2026, 11, 1, tzinfo=timezone.utc) + timedelta(hours=hours)


SETTLED = _at(1000)


def _tree(i, responder, host, root_end, continuation_end, child_end, child_label, labels):
    """A root, an optional continuation (top level) and an optional subagent child."""
    tree = f"t{i}"
    rows = [SessionRow(tree, tree, host, "claude_code", labels[0], f"n{i}", None, _at(root_end), responder)]
    if continuation_end is not None:
        rows.append(SessionRow(f"{tree}c", tree, host, "hermes", labels[1], f"n{i}c", None, _at(continuation_end),
                               None))
    if child_end is not None:
        rows.append(SessionRow(f"{tree}s", tree, host, "claude_code", child_label, f"n{i}s", tree, _at(child_end),
                               None))
    return rows


TREES = st.lists(st.tuples(
    st.sampled_from(["human", "orchestrator", "automated", "unknown", None]),
    st.sampled_from(["central-a", "workstation-a"]),
    st.integers(0, 1100), st.none() | st.integers(0, 1100), st.none() | st.integers(0, 1100),
    st.sampled_from([None, "default", "household"]),
    st.tuples(st.sampled_from([None, "default", "household"]), st.sampled_from([None, "default", "household"])),
    st.booleans()), max_size=8)


class TreeStopsTest(unittest.TestCase):
    @given(TREES)
    def test_only_settled_human_local_unexcluded_unlabeled_trees_and_their_latest_top_level_session(self, specs):
        rows, labeled, expected = [], set(), {}
        for i, (responder, host, root_end, cont_end, child_end, child_label, labels, done) in enumerate(specs):
            tree_rows = _tree(i, responder, host, root_end, cont_end, child_end, child_label, labels)
            rows.extend(tree_rows)
            if done:
                labeled.add(f"t{i}")
            eligible = (responder == "human" and host == "central-a" and not done
                        and all(r.source_label != "household" for r in tree_rows)
                        and all(r.ended_at < SETTLED for r in tree_rows))
            if eligible:
                top = max((r for r in tree_rows if r.parent_key is None), key=lambda r: (r.ended_at, r.key))
                expected[f"t{i}"] = top.native_id
        stops = tree_stops(rows, "central-a", {"household"}, labeled, SETTLED)
        self.assertEqual(expected, {s.tree_key: s.native_id for s in stops})
        self.assertEqual(sorted(stops, key=lambda s: (s.ended_at, s.tree_key), reverse=True), stops)


    @given(TREES, st.data())
    def test_an_excluded_label_on_any_joined_record_excludes_the_tree(self, specs, data):
        rows = [r for i, spec in enumerate(specs) for r in _tree(i, *spec[:7])]
        if not rows:
            return
        target = data.draw(st.sampled_from(rows))
        marked = [r if r is not target else SessionRow(*[getattr(r, f) for f in (
            "key", "tree_key", "host_label", "source", "source_label", "native_id", "parent_key", "ended_at",
            "assignment_responder")], contributing_labels=(r.source_label, "household")) for r in rows]
        stops = tree_stops(marked, "central-a", {"household"}, set(), SETTLED)
        self.assertNotIn(target.tree_key, {s.tree_key for s in stops})


class EvalSetTest(unittest.TestCase):
    def test_the_eval_set_covers_every_class_at_least_twice(self):
        cases = load_eval_set(EVAL_SET)
        self.assertTrue(10 <= len(cases) <= 15)
        self.assertEqual(len(cases), len({c.case_id for c in cases}))
        for reason in StopReason:
            self.assertGreaterEqual(sum(c.expected is reason for c in cases), 2, reason)
