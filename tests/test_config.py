import copy
import json
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.config import ConfigError, HostKind, parse_config
from agent_autonomy_metrics.model import SourceKind

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def base_config(**overrides):
    data = {
        "config_version": 1,
        "host_label": "workstation-a",
        "isolated": False,
        "destination_dir": "/srv/aam/out",
        "state_dir": "/srv/aam/state",
        "sources": [{"kind": "claude_code", "enabled": True}],
    }
    data.update(overrides)
    return data


def object_paths(data, prefix=()):
    """Every (path, object) for the JSON objects nested in a config."""
    if isinstance(data, dict):
        yield prefix, data
        for key, value in data.items():
            yield from object_paths(value, prefix + (key,))
    elif isinstance(data, list):
        for i, value in enumerate(data):
            yield from object_paths(value, prefix + (i,))


def at(data, path):
    for part in path:
        data = data[part]
    return data


class ExampleConfigTest(unittest.TestCase):
    def test_every_shipped_example_config_is_valid(self):
        names = sorted(p.name for p in EXAMPLES.glob("*.json"))
        self.assertGreaterEqual(len(names), 4)
        for name in names:
            with self.subTest(name):
                parse_config(json.loads((EXAMPLES / name).read_text(encoding="utf-8")))

    def test_examples_cover_each_kind_of_host(self):
        kinds = {parse_config(json.loads(p.read_text(encoding="utf-8"))).host_kind for p in EXAMPLES.glob("*.json")}
        self.assertEqual(set(HostKind), kinds)


class ConfigValidationTest(unittest.TestCase):
    example = json.loads((EXAMPLES / "config.linux-central.json").read_text(encoding="utf-8"))
    objects = [p for p, _ in object_paths(example)]

    @given(st.sampled_from(objects), st.from_regex(r"\A[a-z][a-z_]{2,12}\Z"))
    def test_an_unknown_key_anywhere_fails_and_names_the_field(self, path, key):
        data = copy.deepcopy(self.example)
        target = at(data, path)
        if key in target or key == "_comment":
            return
        target[key] = 1
        with self.assertRaises(ConfigError) as caught:
            parse_config(data)
        self.assertIn(key, str(caught.exception))
        self.assertIn("unknown key", str(caught.exception))

    @given(st.sampled_from(objects), st.text(max_size=20))
    def test_comment_keys_are_ignored_anywhere(self, path, text):
        data = copy.deepcopy(self.example)
        at(data, path)["_comment"] = text
        self.assertEqual(parse_config(self.example), parse_config(data))

    @given(st.sampled_from(["config_version", "host_label", "isolated", "destination_dir", "state_dir"]))
    def test_required_fields_are_named_when_missing(self, field):
        data = base_config()
        del data[field]
        with self.assertRaisesRegex(ConfigError, f"^{field}: required"):
            parse_config(data)

    @given(st.sampled_from(["isolated", "backfill_days", "lookback_days", "host_label", "destination_dir"]),
           st.one_of(st.none(), st.lists(st.integers()), st.dictionaries(st.text(), st.integers())))
    def test_wrong_types_name_the_field(self, field, value):
        with self.assertRaisesRegex(ConfigError, f"^{field}: "):
            parse_config(base_config(**{field: value}))

    @given(st.integers().filter(lambda d: not 1 <= d <= 366))
    def test_day_counts_out_of_range_fail(self, days):
        with self.assertRaisesRegex(ConfigError, "^lookback_days"):
            parse_config(base_config(lookback_days=days))

    def test_defaults(self):
        config = parse_config(base_config())
        self.assertEqual((30, 3, "metadata"), (config.backfill_days, config.lookback_days, config.privacy_level.value))
        self.assertEqual(HostKind.MEMBER, config.host_kind)
        self.assertEqual(Path("~/.claude/projects").expanduser(), config.sources[0].path)

    def test_state_dir_inside_destination_is_refused(self):
        with self.assertRaisesRegex(ConfigError, "^state_dir"):
            parse_config(base_config(state_dir="/srv/aam/out/state"))

    def test_repeated_kind_needs_distinct_labels(self):
        hermes = {"kind": "hermes", "path": "/srv/h/state.db"}
        with self.assertRaisesRegex(ConfigError, "needs a label"):
            parse_config(base_config(sources=[hermes, dict(hermes, label="work")]))
        with self.assertRaisesRegex(ConfigError, "repeated label"):
            parse_config(base_config(sources=[dict(hermes, label="a"), dict(hermes, label="a")]))
        config = parse_config(base_config(sources=[dict(hermes, label="a"), dict(hermes, label="b")]))
        self.assertEqual(["a", "b"], [s.label for s in config.sources])

    def test_sources_without_a_known_default_need_a_path(self):
        for kind in ("hermes", "t3_code"):
            with self.subTest(kind), self.assertRaisesRegex(ConfigError, r"^sources\[0\]\.path: required"):
                parse_config(base_config(sources=[{"kind": kind}]))

    def test_unknown_source_kind_is_named(self):
        with self.assertRaisesRegex(ConfigError, r"^sources\[0\]\.kind: unknown source kind 'opencode'"):
            parse_config(base_config(sources=[{"kind": "opencode"}]))

    def test_github_needs_an_allowlist_and_a_central_or_isolated_host(self):
        github = {"kind": "github", "owners": ["example-org"]}
        with self.assertRaisesRegex(ConfigError, "ADR-0031"):
            parse_config(base_config(isolated=True, sources=[{"kind": "github"}]))
        with self.assertRaisesRegex(ConfigError, "ADR-0017"):
            parse_config(base_config(sources=[github]))
        self.assertEqual(SourceKind.GITHUB, parse_config(base_config(isolated=True, sources=[github])).sources[0].kind)

    @given(st.lists(st.text(min_size=1, max_size=30).filter(str.strip), max_size=4))
    def test_hermes_orchestrator_prefixes_are_kept_verbatim(self, prefixes):
        source = {"kind": "hermes", "path": "/tmp/state.db", "orchestrator_prefixes": prefixes}
        self.assertEqual(tuple(prefixes), parse_config(base_config(sources=[source])).sources[0].orchestrator_prefixes)

    @given(st.sampled_from([k.value for k in SourceKind if k is not SourceKind.HERMES]))
    def test_only_hermes_sources_take_orchestrator_prefixes(self, kind):
        source = {"kind": kind, "path": "/tmp/x", "orchestrator_prefixes": ["ORCH-TEST:"]}
        if kind == "github":
            source = {"kind": kind, "owners": ["example-org"], "orchestrator_prefixes": ["ORCH-TEST:"]}
        with self.assertRaisesRegex(ConfigError, r"orchestrator_prefixes: only hermes sources"):
            parse_config(base_config(isolated=True, sources=[source]))

    @given(st.sampled_from(["", "   ", 7, None, ["x"]]))
    def test_a_blank_or_non_text_prefix_is_refused(self, bad):
        source = {"kind": "hermes", "path": "/tmp/state.db", "orchestrator_prefixes": ["ok", bad]}
        with self.assertRaisesRegex(ConfigError, r"orchestrator_prefixes\[1\]: expected non-empty text"):
            parse_config(base_config(sources=[source]))

    def test_isolated_host_has_no_pull_section(self):
        pull = [{"host_label": "workstation-b", "ssh_target": "b.example", "remote_destination_dir": "out",
                 "expected_sources": ["claude_code"]}]
        with self.assertRaisesRegex(ConfigError, "^pull: an isolated host"):
            parse_config(base_config(isolated=True, pull=pull))
        self.assertEqual(HostKind.CENTRAL, parse_config(base_config(pull=pull)).host_kind)

    def test_pull_is_a_non_empty_list_or_absent(self):
        with self.assertRaisesRegex(ConfigError, "^pull: must list at least one host"):
            parse_config(base_config(pull=[]))
        with self.assertRaisesRegex(ConfigError, "^pull: expected list"):
            parse_config(base_config(isolated=True, pull=None))

    def test_pull_cannot_list_this_host(self):
        pull = [{"host_label": "workstation-a", "ssh_target": "a.example", "remote_destination_dir": "out",
                 "expected_sources": []}]
        with self.assertRaisesRegex(ConfigError, "^pull: each host_label"):
            parse_config(base_config(pull=pull))

    def test_ssh_target_cannot_smuggle_options(self):
        pull = [{"host_label": "workstation-b", "ssh_target": "-oProxyCommand=x", "remote_destination_dir": "out",
                 "expected_sources": []}]
        with self.assertRaisesRegex(ConfigError, r"ssh_target"):
            parse_config(base_config(pull=pull))
