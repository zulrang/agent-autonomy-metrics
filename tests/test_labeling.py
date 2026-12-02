import contextlib
import io
import ipaddress
import json
import os
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics import cli
from agent_autonomy_metrics.config import ConfigError, LabelingConfig, parse_config
from agent_autonomy_metrics.labeling import EVAL_SET, load_eval_set, run_eval, run_labeling
from agent_autonomy_metrics.local_model import LocalModel, ModelError, ModelUnavailable
from agent_autonomy_metrics.stop_reasons import LABELER_VERSION, StopReason
from tests.fake_model import FakeModelServer, write_claude_session
from tests.helpers import TempDirTestCase
from tests.test_config import base_config

PULL = [{"host_label": "workstation-b", "ssh_target": "workstation-b.example",
         "remote_destination_dir": "~/out", "expected_sources": ["claude_code"]}]


class LabelingConfigTest(unittest.TestCase):
    def test_labeling_is_off_by_default(self):
        self.assertEqual(LabelingConfig(), parse_config(base_config()).labeling)
        self.assertFalse(LabelingConfig().enabled)

    @given(st.ip_addresses())
    def test_only_a_loopback_endpoint_is_accepted(self, address):
        host = f"[{address}]" if address.version == 6 else str(address)
        data = base_config(labeling={"endpoint": f"http://{host}:11434/v1"})
        if address.is_loopback:
            self.assertEqual(f"http://{host}:11434/v1", parse_config(data).labeling.endpoint)
        else:
            with self.assertRaisesRegex(ConfigError, "labeling.endpoint: must be a loopback"):
                parse_config(data)

    @given(st.from_regex(r"\A[a-z][a-z0-9-]{0,20}(\.[a-z]{2,6}){0,2}\Z").filter(lambda h: h != "localhost"))
    def test_a_host_name_other_than_localhost_is_refused(self, host):
        with self.assertRaises(ConfigError):
            parse_config(base_config(labeling={"endpoint": f"http://{host}:8080/v1"}))

    def test_localhost_and_ipv6_loopback_are_loopback(self):
        for url in ("http://localhost:11434/v1", "http://[::1]:8080/v1", "https://127.0.0.2/v1/"):
            self.assertEqual(url.rstrip("/"), parse_config(base_config(labeling={"endpoint": url})).labeling.endpoint)

    def test_credentials_and_other_schemes_are_refused(self):
        for url in ("http://user:pw@127.0.0.1/v1", "ftp://127.0.0.1/v1", "127.0.0.1:11434", "http://127.0.0.1:x/v1"):
            with self.assertRaises(ConfigError, msg=url):
                parse_config(base_config(labeling={"endpoint": url}))

    def test_only_the_central_host_may_enable_labeling(self):
        with self.assertRaisesRegex(ConfigError, "only the central host"):
            parse_config(base_config(labeling={"enabled": True}))
        self.assertTrue(parse_config(base_config(pull=PULL, labeling={"enabled": True})).labeling.enabled)

    def test_unknown_labeling_keys_and_bad_values_are_errors(self):
        for labeling in ({"modle": "x"}, {"max_trees_per_run": 0}, {"timeout_seconds": True}, {"model": " "},
                         {"exclude_source_labels": ["has space"]}, {"enabled": "yes"}):
            with self.assertRaises(ConfigError, msg=labeling):
                parse_config(base_config(labeling=labeling))


class LocalModelTest(unittest.TestCase):
    def model(self, url, timeout=10):
        return LocalModel(LabelingConfig(endpoint=url, model="test-model", timeout_seconds=timeout))

    def test_a_completion_is_the_first_choice_text(self):
        with FakeModelServer(lambda messages: " done ") as server:
            self.assertEqual(" done ", self.model(server.base_url).complete([{"role": "user", "content": "x"}]))
        [request] = server.requests
        self.assertEqual("/v1/chat/completions", request["path"])
        self.assertEqual(("test-model", 0, False), (request["body"]["model"], request["body"]["temperature"],
                                                    request["body"]["stream"]))

    def test_proxy_settings_in_the_environment_are_ignored(self):
        with FakeModelServer() as server, mock.patch.dict(os.environ, {
                "http_proxy": "http://203.0.113.9:3128", "HTTP_PROXY": "http://203.0.113.9:3128",
                "no_proxy": "", "NO_PROXY": ""}):
            self.assertEqual("done", self.model(server.base_url).complete([]))

    def test_a_redirect_is_refused_and_never_followed(self):
        with FakeModelServer() as elsewhere:
            with FakeModelServer(redirect_to=elsewhere.base_url + "/chat/completions") as server:
                with self.assertRaisesRegex(ModelError, "HTTP 307"):
                    self.model(server.base_url).complete([{"role": "user", "content": "secret"}])
        self.assertEqual([], elsewhere.requests)

    def test_a_malformed_reply_is_a_model_error_that_never_quotes_the_server(self):
        import socket
        import threading
        sentinel = "SERVER-SENTINEL-9d41"
        for raw in (f"{sentinel} garbage\r\n\r\n", "HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{\"choi"):
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)

            def serve():
                conn, _ = listener.accept()
                conn.recv(65536)
                conn.sendall(raw.encode("ascii"))
                conn.close()

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{listener.getsockname()[1]}/v1"
            with self.assertRaises(ModelError) as caught:
                self.model(url, timeout=5).complete([])
            thread.join(5)
            listener.close()
            self.assertNotIn(sentinel, str(caught.exception))

    def test_an_error_status_is_a_model_error_and_a_closed_port_is_unavailable(self):
        with FakeModelServer(status=500) as server:
            with self.assertRaisesRegex(ModelError, "HTTP 500"):
                self.model(server.base_url).complete([])
            url = server.base_url
        with self.assertRaises(ModelUnavailable):
            self.model(url, timeout=2).complete([])


def _labels(db):
    conn = sqlite3.connect(str(db))
    try:
        return conn.execute("SELECT tree_key, labeler_version, reason, model FROM stop_labels "
                            "ORDER BY tree_key").fetchall()
    finally:
        conn.close()


class LabelCommandTest(TempDirTestCase):
    """`label` end to end through the CLI, against the fake endpoint."""

    def setUp(self):
        super().setUp()
        self.start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=3)
        write_claude_session(self.tmp / "default", "s-done", self.start, ["Working on it.", "All done, tests pass."])
        write_claude_session(self.tmp / "default", "s-ask", self.start + timedelta(hours=1),
                             ["Found two options. Which one do you want?", "the second"])
        write_claude_session(self.tmp / "household", "s-home", self.start, ["Reminder set for dinner."])

    def config_path(self, url, **labeling):
        data = base_config(
            host_label="central-a", destination_dir=str(self.tmp / "out"), state_dir=str(self.tmp / "state"),
            pull=PULL, sources=[
                {"kind": "claude_code", "label": "default", "path": str(self.tmp / "default")},
                {"kind": "claude_code", "label": "household", "path": str(self.tmp / "household")}],
            labeling=dict({"enabled": True, "endpoint": url, "model": "test-model",
                           "exclude_source_labels": ["household"]}, **labeling))
        path = self.tmp / "config.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def run_cli(self, config, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = cli.main(["--config", config, *args])
        return status, out.getvalue(), err.getvalue()

    def collect_and_merge(self, config):
        self.assertEqual(0, self.run_cli(config, "collect")[0])
        self.assertEqual(0, self.run_cli(config, "merge")[0])

    def test_labels_land_in_both_stores_and_survive_a_merge(self):
        reply = lambda messages: "blocked_on_human" if "Which one" in messages[1]["content"] else "done"
        with FakeModelServer(reply) as server:
            config = self.config_path(server.base_url)
            self.collect_and_merge(config)
            status, out, _ = self.run_cli(config, "label")
            self.assertEqual(0, status, out)
            self.assertEqual(2, len(server.requests), "the household tree is never sent")
            self.assertIn("the second", server.requests[0]["body"]["messages"][1]["content"])
            self.assertEqual(0, self.run_cli(config, "label")[0])
            self.assertEqual(2, len(server.requests), "a labeled tree is not labeled again")
        want = [("central-a/claude_code/default/s-ask", LABELER_VERSION, "blocked_on_human", "test-model"),
                ("central-a/claude_code/default/s-done", LABELER_VERSION, "done", "test-model")]
        self.assertEqual(want, _labels(self.tmp / "state" / "labels.sqlite"))
        self.assertEqual(want, _labels(self.tmp / "state" / "merged.sqlite"))
        self.run_cli(config, "merge")
        self.assertEqual(want, _labels(self.tmp / "state" / "merged.sqlite"), "merge copies the labels back in")

    def test_an_invalid_reply_is_other_and_counted(self):
        with FakeModelServer(lambda messages: "I think the agent finished") as server:
            config = self.config_path(server.base_url, max_trees_per_run=1)
            self.collect_and_merge(config)
            status, out, _ = self.run_cli(config, "label")
        self.assertEqual(0, status)
        self.assertIn("invalid model replies (stored as other): 1", out)
        self.assertIn("skipped, over max_trees_per_run: 1", out)
        self.assertEqual(["other"], [r[2] for r in _labels(self.tmp / "state" / "labels.sqlite")])

    def test_an_unreachable_endpoint_stops_the_run_and_stores_nothing(self):
        with FakeModelServer() as server:
            url = server.base_url
        config = self.config_path(url, timeout_seconds=2)
        self.collect_and_merge(config)
        status, out, _ = self.run_cli(config, "label")
        self.assertEqual(1, status)
        self.assertIn("stopped early: model endpoint unavailable", out)
        self.assertEqual([], _labels(self.tmp / "state" / "merged.sqlite"))

    def test_label_refuses_when_off_or_not_central(self):
        config = self.config_path("http://127.0.0.1:9/v1", enabled=False)
        self.collect_and_merge(config)
        status, _, err = self.run_cli(config, "label")
        self.assertEqual((2, True), (status, "labeling is off" in err))


class EvalTest(unittest.TestCase):
    def test_a_perfect_model_scores_every_class_fully(self):
        cases = load_eval_set(EVAL_SET)
        answers = {c.context: c.expected.value for c in cases}
        by_prompt = {}
        from agent_autonomy_metrics.stop_reasons import prompt_messages
        for context, label in answers.items():
            by_prompt[prompt_messages(context)[1]["content"]] = label
        result = run_eval(cases, lambda messages: by_prompt[messages[1]["content"]])
        self.assertEqual({r: (2, 2) for r in StopReason}, result.per_class)
        self.assertEqual((0, 0), (result.invalid_replies, result.model_errors))
        self.assertIn("overall                14/14  100%", "\n".join(result.lines()))

    def test_label_eval_scores_the_configured_endpoint(self):
        with FakeModelServer(lambda messages: "nonsense") as server, \
                unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            path = os.path.join(os.path.dirname(__file__), "..", "examples", "config.linux-central.json")
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            data["labeling"]["endpoint"] = server.base_url
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                config = os.path.join(tmp, "config.json")
                with open(config, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                status = cli.main(["--config", config, "label-eval"])
        self.assertEqual(0, status)
        self.assertIn("invalid replies: 14", out.getvalue())
        self.assertIn("other                  2/2  100%", out.getvalue(), "an invalid reply counts as other")
        self.assertEqual(14, len(server.requests))
