import os
import shutil
import unittest
from datetime import datetime, timezone

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.model import Ask, Assignment, Intervention, InterventionKind, Responder, SessionRole
from agent_autonomy_metrics.sources import cursor_agent
from tests.helpers import FIXED_SALT, FIXTURES, TempDirTestCase, source_golden

BASIC = FIXTURES / "cursor_agent" / "basic" / "projects"
C1 = "0190bbbb-0000-7000-8000-000000000001"
S1 = "0190bbbb-0000-7000-8000-000000000002"
C2 = "0190bbbb-0000-7000-8000-000000000003"
MTIMES = {C1: datetime(2026, 11, 20, 9, 30, tzinfo=timezone.utc), S1: datetime(2026, 11, 20, 9, 10, tzinfo=timezone.utc),
          C2: datetime(2026, 10, 1, 9, 5, tzinfo=timezone.utc)}


def utc(h, m):
    return datetime(2026, 11, 20, h, m, tzinfo=timezone.utc)


def with_mtimes(tmp):
    """Copy the fixture and set each file's mtime, which a checkout does not keep."""
    projects = tmp / "projects"
    shutil.copytree(str(BASIC), str(projects))
    for path in projects.rglob("*.jsonl"):
        stamp = MTIMES[path.stem].timestamp()
        os.utime(str(path), (stamp, stamp))
    return projects


class CursorGoldenTest(TempDirTestCase):
    def test_basic_fixture_matches_golden(self):
        projects = with_mtimes(self.tmp)
        records = source_golden(self, cursor_agent.read, {"kind": "cursor_agent", "path": str(projects)},
                                "cursor_agent/basic.json")
        self.assertEqual({C1, f"{C1}/{S1}"}, {r.native_id for r in records}, "the October conversation is outside the window")

    def test_counts_only_matches_golden(self):
        projects = with_mtimes(self.tmp)
        source_golden(self, cursor_agent.read, {"kind": "cursor_agent", "path": str(projects)},
                      "cursor_agent/basic-counts-only.json", privacy_level="counts-only")


class CursorExtractionTest(TempDirTestCase):
    def setUp(self):
        super().setUp()
        projects = with_mtimes(self.tmp)
        base = next(projects.glob("*/agent-transcripts"))
        self.s = cursor_agent.read_transcript(base / C1 / f"{C1}.jsonl", FIXED_SALT)
        self.sub = cursor_agent.read_transcript(base / C1 / "subagents" / f"{S1}.jsonl", FIXED_SALT)

    def kinds(self, session, cls):
        return [e for e in session.events if isinstance(e, cls)]

    def test_session_times_come_from_the_timestamp_tags_and_the_file_mtime(self):
        self.assertEqual((utc(9, 0), utc(9, 30)), (self.s.started_at, self.s.ended_at))

    def test_a_transcript_with_no_tags_uses_the_mtime_for_both_ends(self):
        self.assertEqual((MTIMES[S1], MTIMES[S1]), (self.sub.started_at, self.sub.ended_at))

    def test_inputs_are_assignment_then_answer_then_follow_up_all_unknown(self):
        self.assertEqual([Assignment(utc(9, 0), Responder.UNKNOWN)], self.kinds(self.s, Assignment))
        self.assertEqual([(InterventionKind.ANSWER, utc(9, 5)), (InterventionKind.FOLLOW_UP, utc(9, 5))],
                         [(e.kind, e.at) for e in self.kinds(self.s, Intervention)])
        self.assertEqual({Responder.UNKNOWN}, {e.responder for e in self.s.events})

    def test_plain_text_ask_from_the_last_message_before_the_next_input(self):
        [ask] = self.kinds(self.s, Ask)
        self.assertEqual((FIXED_SALT.hash_text("Should I also add a password reset link?"), utc(9, 5)),
                         (ask.text_hash, ask.answered_at))

    def test_tool_calls_are_counted_per_turn_from_tool_use_blocks(self):
        self.assertEqual([2, 2, 1], [t.tool_calls for t in self.s.turns])

    def test_every_role_is_unknown_and_a_subagent_only_names_its_conversation(self):
        self.assertEqual((SessionRole.UNKNOWN, SessionRole.UNKNOWN), (self.s.role, self.sub.role))
        self.assertEqual((f"{C1}/{S1}", C1), (self.sub.native_id, self.sub.parent.native_id))

    def test_no_tokens_cost_or_repository_are_invented(self):
        self.assertEqual((0, None, None, None), (self.s.tokens.input, self.s.cost_usd, self.s.cwd, self.s.branch))

    def test_pr_urls_in_text_are_kept(self):
        self.assertEqual({"example-org/example-repo#12"}, set(self.s.pr_refs))


class CursorTimestampTest(unittest.TestCase):
    def test_tag_formats(self):
        self.assertEqual(utc(21, 20).replace(day=23, month=7), cursor_agent.tag_time(
            "x <timestamp>Thursday, Jul 23, 2026, 9:20 PM</timestamp>"))
        self.assertIsNone(cursor_agent.tag_time("no tag"))
        self.assertIsNone(cursor_agent.tag_time("<timestamp>sometime soon</timestamp>"))

    @given(st.datetimes(min_value=datetime(2024, 1, 1), max_value=datetime(2030, 1, 1)))
    def test_tag_time_round_trips_minutes(self, when):
        text = "<timestamp>%s %d, %d, %s</timestamp>" % (
            when.strftime("%A, %b"), when.day, when.year, when.strftime("%I:%M %p").lstrip("0"))
        got = cursor_agent.tag_time(text)
        self.assertEqual(when.replace(second=0, microsecond=0, tzinfo=timezone.utc), got)


class CursorLocaleTest(unittest.TestCase):
    """Tag times are English whatever the process locale is."""

    def test_tags_parse_under_a_non_english_time_locale(self):
        import _strptime
        from unittest import mock
        german = _strptime.LocaleTime()
        german.f_month = ["", "januar", "februar", "märz", "april", "mai", "juni", "juli", "august",
                          "september", "oktober", "november", "dezember"]
        german.a_month = ["", "jan", "feb", "mär", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "dez"]
        german.f_weekday = ["montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"]
        german.a_weekday = ["mo", "di", "mi", "do", "fr", "sa", "so"]
        german.am_pm = ["", ""]
        with mock.patch.object(_strptime, "_TimeRE_cache", _strptime.TimeRE(german)), \
                mock.patch.object(_strptime, "_regex_cache", {}):
            got = cursor_agent.tag_time("<timestamp>Thursday, Jul 23, 2026, 11:20 PM</timestamp>")
        self.assertEqual(datetime(2026, 7, 23, 23, 20, tzinfo=timezone.utc), got)

    @given(st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2099, 12, 31)), st.booleans())
    def test_every_english_tag_round_trips(self, moment, full_month):
        months = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                  "October", "November", "December"]
        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        month = months[moment.month - 1] if full_month else months[moment.month - 1][:3]
        hour = moment.hour % 12 or 12
        tag = (f"<timestamp>{days[moment.weekday()]}, {month} {moment.day}, {moment.year}, "
               f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}</timestamp>")
        expected = moment.replace(second=0, microsecond=0, tzinfo=timezone.utc)
        self.assertEqual(expected, cursor_agent.tag_time(tag))
