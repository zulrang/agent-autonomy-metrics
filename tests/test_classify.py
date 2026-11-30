"""The plain-text ask classifier against its labeled synthetic set (ADR-0013)."""
import json
import unittest

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.classify import PLAIN_TEXT_ASK_VERSION, plain_text_ask
from tests.helpers import FIXTURES

LABELED = FIXTURES / "classifier" / f"plain_text_ask_v{PLAIN_TEXT_ASK_VERSION}.jsonl"


class PlainTextAskTest(unittest.TestCase):
    def test_labeled_set(self):
        cases = [json.loads(line) for line in LABELED.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertGreaterEqual(len(cases), 20)
        wrong = [c["text"] for c in cases if (plain_text_ask(c["text"]) is not None) != c["is_ask"]]
        self.assertEqual([], wrong)

    @given(st.text(), st.text(alphabet="abc .", min_size=1))
    def test_question_marks_inside_code_blocks_never_make_an_ask(self, code, prose):
        message = f"```\n{code.replace('`', '')}?\n```\n\n{prose.rstrip('?')}."
        self.assertIsNone(plain_text_ask(message))

    @given(st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=200))
    def test_an_ask_is_always_part_of_the_message(self, text):
        ask = plain_text_ask(text)
        if ask is not None:
            self.assertIn(ask.text, text)

    def test_an_inline_code_block_inside_the_asking_paragraph(self):
        message = "Run ```make test``` first, or should I skip it?"
        ask = plain_text_ask(message)
        self.assertIsNotNone(ask)
        self.assertIn(ask.text, message)
