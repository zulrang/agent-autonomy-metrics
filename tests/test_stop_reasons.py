import unittest
from datetime import datetime, timedelta, timezone

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.labeling import EVAL_SET, load_eval_set
from agent_autonomy_metrics.stop_reasons import (
    LABELER_MARKER,
    SessionRow,
    Speaker,
    StopReason,
    Utterance,
    Window,
    eval_prompt,
    is_labeler_prompt,
    parse_reply,
    resume_prompt,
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


class PromptTest(unittest.TestCase):
    def test_the_resume_prompt_is_marked_names_every_label_and_carries_no_session_text(self):
        prompt = resume_prompt()
        self.assertTrue(is_labeler_prompt(prompt))
        for label in StopReason:
            self.assertIn(label.value, prompt)
        self.assertEqual(prompt, resume_prompt(), "fixed text: nothing from a session goes into it")

    @given(UTTERANCES)
    def test_the_eval_prompt_is_marked_and_carries_every_synthetic_message(self, utterances):
        prompt = eval_prompt(utterances)
        self.assertTrue(prompt.startswith(LABELER_MARKER))
        for u in utterances:
            self.assertIn(u.text, prompt)


def _at(hours):
    return datetime(2026, 11, 1, tzinfo=timezone.utc) + timedelta(hours=hours)


WINDOW = Window(_at(500), _at(1000))


def _tree(i, responder, host, root_end, continuation_end, child_end, child_label, labels, source="claude_code",
          cyclic=False):
    """A root, an optional continuation (top level) and an optional subagent child. A `cyclic` root names
    its child (or, with no child, itself) as parent: a parent-link cycle the merge roots at the root."""
    tree = f"t{i}"
    root_parent = (f"{tree}s" if child_end is not None else tree) if cyclic else None
    rows = [SessionRow(tree, tree, host, source, labels[0], f"n{i}", root_parent, _at(root_end), responder)]
    if continuation_end is not None:
        rows.append(SessionRow(f"{tree}c", tree, host, "codex", labels[1], f"n{i}c", None, _at(continuation_end),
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
    st.sampled_from(["claude_code", "hermes", "t3_code"]),
    st.none() | st.integers(0, 1100), st.booleans()), max_size=8)


class TreeStopsTest(unittest.TestCase):
    @given(TREES)
    def test_only_due_human_local_unexcluded_trees_with_an_enabled_source_and_their_latest_top_level_session(
            self, specs):
        rows, labeled, expected = [], {}, {}
        for i, (responder, host, root_end, cont_end, child_end, child_label, labels, source, label_hour, cyclic) \
                in enumerate(specs):
            tree_rows = _tree(i, responder, host, root_end, cont_end, child_end, child_label, labels, source, cyclic)
            rows.extend(tree_rows)
            if label_hour is not None:
                labeled[f"t{i}"] = _at(label_hour)
            last = max(r.ended_at for r in tree_rows)
            top = max((r for r in tree_rows if r.parent_key is None or r.key == r.tree_key),
                      key=lambda r: (r.ended_at, r.key))
            due = (responder == "human" and host == "central-a"
                   and all(r.source_label != "household" for r in tree_rows)
                   and WINDOW.active_after <= last <= WINDOW.idle_since
                   and (label_hour is None or _at(label_hour) < last)
                   and top.source in ("claude_code", "codex"))
            if due:
                expected[f"t{i}"] = top.native_id
        stops = tree_stops(rows, "central-a", {"claude_code", "codex"}, {"household"}, labeled, WINDOW)
        self.assertEqual(expected, {s.tree_key: s.native_id for s in stops})
        self.assertEqual(sorted(stops, key=lambda s: (s.ended_at, s.tree_key), reverse=True), stops)

    @given(st.integers(500, 1000), st.none() | st.integers(500, 1000), st.none() | st.integers(500, 1000),
           st.booleans())
    def test_a_due_tree_stops_at_its_latest_top_level_session_whatever_its_root_links_to(
            self, root_end, cont_end, child_end, cyclic):
        """A parent-link cycle is one tree rooted at a Session that still has a parent (#14).
        That root is top level all the same, so a due tree always has a stop."""
        rows = _tree(0, "human", "central-a", root_end, cont_end, child_end, None, (None, None), cyclic=cyclic)
        top_level = [r for r in rows if r.parent_key is None or r.key == r.tree_key]
        [stop] = tree_stops(rows, "central-a", {"claude_code", "codex"}, set(), {}, WINDOW)
        self.assertEqual(max(top_level, key=lambda r: (r.ended_at, r.key)).native_id, stop.native_id)

    @given(TREES, st.data())
    def test_an_excluded_label_on_any_joined_record_excludes_the_tree(self, specs, data):
        rows = [r for i, spec in enumerate(specs) for r in _tree(i, *spec[:8])]
        if not rows:
            return
        target = data.draw(st.sampled_from(rows))
        marked = [r if r is not target else SessionRow(*[getattr(r, f) for f in (
            "key", "tree_key", "host_label", "source", "source_label", "native_id", "parent_key", "ended_at",
            "assignment_responder")], contributing_labels=(r.source_label, "household")) for r in rows]
        stops = tree_stops(marked, "central-a", {"claude_code", "codex"}, {"household"}, {}, WINDOW)
        self.assertNotIn(target.tree_key, {s.tree_key for s in stops})

    def test_a_window_cannot_close_before_it_opens(self):
        with self.assertRaises(ValueError):
            Window(_at(2), _at(1))


class EvalSetTest(unittest.TestCase):
    def test_the_eval_set_covers_every_class_at_least_twice(self):
        cases = load_eval_set(EVAL_SET)
        self.assertTrue(10 <= len(cases) <= 15)
        self.assertEqual(len(cases), len({c.case_id for c in cases}))
        for reason in StopReason:
            self.assertGreaterEqual(sum(c.expected is reason for c in cases), 2, reason)
