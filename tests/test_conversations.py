"""The text readers `label` uses to rebuild a stop's context from a source store (ADR-0045)."""
from datetime import datetime, timezone

from agent_autonomy_metrics.collect import CollectContext
from agent_autonomy_metrics.config import SqliteOptions
from agent_autonomy_metrics.model import SessionRole
from agent_autonomy_metrics.sources import claude_code, codex, hermes
from agent_autonomy_metrics.stop_reasons import Speaker, Utterance, stop_context
from tests.helpers import FIXED_SALT, FIXTURES, TempDirTestCase
from tests.test_source_hermes import FIXTURE_DIR, build_db

NO_COPY = SqliteOptions(copy_fallback=False)
SINCE, NOW = datetime(2020, 1, 1, tzinfo=timezone.utc), datetime(2026, 11, 29, 4, tzinfo=timezone.utc)


class ConversationReaderTest(TempDirTestCase):
    def sources(self):
        hermes_db = build_db(self.tmp / "default.db", (FIXTURE_DIR / "default.sql").read_text(encoding="utf-8"))
        config = self.make_config(isolated=True, sources=[
            {"kind": "claude_code", "path": str(FIXTURES / "claude_code" / "basic" / "projects")},
            {"kind": "codex", "path": str(FIXTURES / "codex" / "basic" / "sessions")},
            {"kind": "hermes", "label": "default", "path": str(hermes_db)}])
        return list(zip(config.sources, (claude_code, codex, hermes)))

    def test_every_top_level_session_a_reader_collects_has_readable_text(self):
        """For each fixture Session the collector reads, the text reader finds it, and gives only non-empty
        text with no agent message repeated back to back."""
        for source, module in self.sources():
            ctx = CollectContext(SINCE, NOW, FIXED_SALT, "workstation-a", NO_COPY)
            sessions = [s for s in module.read(source, ctx).sessions
                        if s.role not in (SessionRole.SUBAGENT, SessionRole.DELEGATE)]
            self.assertTrue(sessions, source.display)
            for session in sessions:
                with self.subTest(source=source.display, session=session.native_id):
                    said = module.conversation(source, session.native_id, NO_COPY)
                    self.assertIsNotNone(said)
                    self.assertTrue(all(u.text.strip() for u in said))
                    self.assertFalse(any(a.speaker is b.speaker is Speaker.AGENT and a.text == b.text
                                         for a, b in zip(said, said[1:])))

    def test_an_unknown_session_is_not_found(self):
        for source, module in self.sources():
            self.assertIsNone(module.conversation(source, "no-such-session", NO_COPY), source.display)

    def test_claude_code_text_leaves_out_tool_results_and_meta_lines(self):
        source, _ = self.sources()[0]
        said = claude_code.conversation(source, "s-cli-1", NO_COPY)
        self.assertIn(Utterance(Speaker.AGENT, "The form is in place.\n\n```\nwhat? not an ask\n```\n\n"
                                               "Should I also add a password reset link?"), said)
        self.assertIn(Utterance(Speaker.USER, "Yes, add it."), said)
        self.assertFalse(any("User answered" in u.text for u in said), "a tool result is not the user speaking")
        self.assertIsNotNone(stop_context(said))
