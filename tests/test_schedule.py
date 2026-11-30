from agent_autonomy_metrics.schedule import snippet
from tests.helpers import TempDirTestCase, assert_golden

PULL = [{"host_label": "workstation-b", "ssh_target": "b.example", "remote_destination_dir": "out",
         "expected_sources": ["claude_code"]}]


class PrintScheduleTest(TempDirTestCase):
    def test_snippets_match_golden_for_each_os_and_host_kind(self):
        configs = {"member": self.make_config(), "isolated": self.make_config(isolated=True),
                   "central": self.make_config(host_label="central-a", pull=PULL)}
        paths = {"linux": ("/usr/bin/python3", "/opt/aam/aam.py", "/etc/aam/config.json"),
                 "darwin": ("/usr/bin/python3", "/opt/aam/aam.py", "/opt/aam/config.json"),
                 "win32": ("C:\\Python39\\python.exe", "C:\\aam\\aam.py", "C:\\aam\\config.json")}
        for platform, (python, runner, config_path) in paths.items():
            for kind, config in configs.items():
                with self.subTest(platform=platform, kind=kind):
                    text = snippet(config, platform=platform, python=python, runner=runner, config_path=config_path)
                    assert_golden(self, f"schedule/{platform}-{kind}.txt", text)

    def test_printing_a_schedule_creates_no_files(self):
        before = sorted(self.tmp.rglob("*"))
        snippet(self.make_config(), platform="linux", python="/usr/bin/python3", runner="/opt/aam/aam.py",
                config_path="/etc/aam/config.json")
        self.assertEqual(before, sorted(self.tmp.rglob("*")))
