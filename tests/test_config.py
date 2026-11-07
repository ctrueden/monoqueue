#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# test_config.py
# ------------------------------------------------------------------------

import tempfile
import unittest
from pathlib import Path

from monoqueue import Monoqueue
from monoqueue.config import Config
from monoqueue.log import log


class TestConfig(unittest.TestCase):
    def test_rule_groups_run_in_order(self):
        c = Config(
            rules={
                "deadlines": {"due": "seconds_until_due < 0 -> +20: overdue"},
                "community": {
                    "first": "issue/draft -> /2: draft",
                    "second": "tabs -> +3: tab",
                },
            }
        )
        self.assertEqual(
            ["seconds_until_due < 0", "issue/draft", "tabs"],
            [expression for expression, _ in c.rule_list()],
        )
        with self.assertRaises(ValueError):
            Config(rules={"g": {"bad": "no arrow"}}).rule_list()

    def test_action_overrides_agent_and_general(self):
        c = Config(
            settings={
                "general": {"about": "Me", "code_dir": "~/src"},
                "agent": {"model": "sonnet", "command": "claude"},
                "triage": {"model": "haiku"},
            }
        )
        self.assertEqual(
            {"about": "Me", "code_dir": "~/src", "model": "haiku", "command": "claude"},
            c.action("triage"),
        )
        self.assertEqual("sonnet", c.action("work")["model"])

    def test_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            (config_dir / "rules.conf").write_text(
                "[tabs]\nopen = tabs -> +3: open in a tab  # A comment.\n"
            )
            (config_dir / "sources.conf").write_text(
                "[forum.example.com]\nhandler = discourse\nquery = #dev\n\n[tabs]\n"
            )
            (config_dir / "settings.conf").write_text("[promote]\nrepo = me/tasks\n")
            secrets = config_dir / "secrets.conf"
            secrets.write_text(
                "[forum.example.com]\nkey = secret\n\n[nowhere]\nkey = lost\n"
            )
            secrets.chmod(0o600)

            with self.assertLogs(log, "WARNING") as logs:
                c = Config.load(config_dir)
            self.assertEqual(1, len(logs.output))
            self.assertIn("no source [nowhere]", logs.output[0])
            self.assertEqual([("tabs", "+3: open in a tab")], c.rule_list())
            self.assertEqual(
                {"handler": "discourse", "query": "#dev", "key": "secret"},
                c.sources["forum.example.com"],
            )
            self.assertEqual(["forum.example.com", "tabs"], list(c.sources))
            self.assertEqual("me/tasks", c.action("promote")["repo"])
            self.assertEqual(config_dir / "rules.conf", c.rules_path)

            secrets.chmod(0o644)
            with self.assertLogs(log, "WARNING") as logs:
                Config.load(config_dir)
            self.assertIn("chmod 600", logs.output[0])

    def test_load_without_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            (config_dir / "sources.conf").write_text("[tabs]\n")
            self.assertEqual({"tabs": {}}, Config.load(config_dir).sources)

    def test_reload_rules(self):
        mq = Monoqueue(Config(rules={"g": {"r": "tabs -> +3: tab"}}))
        mq.put("https://example.com/a", {"tabs": [{}]})
        mq._score()
        self.assertEqual(4, mq.impact("https://example.com/a").value)
        mq.reload_rules(Config(rules={"g": {"r": "tabs -> +9: tab"}}))
        self.assertEqual(10, mq.impact("https://example.com/a").value)


if __name__ == "__main__":
    unittest.main()
