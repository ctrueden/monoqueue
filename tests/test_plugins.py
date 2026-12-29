#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# test_plugins.py
# ------------------------------------------------------------------------

import contextlib
import io
import subprocess
import sys
import unittest
from importlib.metadata import entry_points
from unittest import mock

from monoqueue import Monoqueue, cli, plugins, tui
from monoqueue.agent.plugin import AgentPlugin
from monoqueue.config import Config
from monoqueue.log import log
from monoqueue.plugins import Action, Command, Plugin

AGENT = Config(settings={"plugins": {"enable": "agent"}})
URL = "https://example.com/a"


class Fake(Plugin):
    def commands(self):
        return {
            "fake": Command(lambda args: len(args), "do something fake"),
            "up": Command(lambda args: 9, "take over mq up"),
        }

    def actions(self):
        return [
            Action("zZ", "(Z)ap", lambda ui: ui.show(f"Zapped {ui.url}")),
            Action("q", "(q)uash", lambda ui: None),
            Action("tT", "(T)ap", lambda ui: 1 / 0),
        ]


class Broken(Plugin):
    def __init__(self, config):
        raise RuntimeError("Oh no")


def _install(**classes):
    """
    Pretend that packages providing the given plugins are installed.
    """

    def find(group, name):
        if group == plugins.PLUGINS and name in classes:
            return mock.Mock(load=lambda: classes[name])
        return None

    return mock.patch.object(plugins, "_find", side_effect=find)


def _config(enable):
    return Config(settings={"plugins": {"enable": enable}})


class TestEntryPoints(unittest.TestCase):
    def test_our_own_load(self):
        for group in (plugins.SOURCES, plugins.PLUGINS):
            ours = [e for e in entry_points(group=group) if e.dist.name == "monoqueue"]
            self.assertTrue(ours)
            for ep in ours:
                with self.subTest(group=group, name=ep.name):
                    self.assertTrue(callable(ep.load()))

    def test_unknown_source(self):
        with self.assertRaisesRegex(ValueError, "Unsupported source type: bogus"):
            plugins.source_handler("bogus")


class TestLoadPlugins(unittest.TestCase):
    def test_none_by_default(self):
        self.assertEqual([], plugins.load_plugins(Config()))

    def test_enabled(self):
        self.assertEqual(["a", "b", "c"], plugins.enabled(_config("a, b\nc a")))
        (plugin,) = plugins.load_plugins(AGENT)
        self.assertIsInstance(plugin, AgentPlugin)

    def test_missing_and_broken_are_skipped(self):
        with (
            _install(fake=Fake, broken=Broken),
            self.assertLogs(log, "WARNING") as logs,
        ):
            loaded = plugins.load_plugins(_config("missing, broken, fake"))
        self.assertEqual([Fake], [type(p) for p in loaded])
        self.assertIn("No such plugin is installed: missing", logs.output[0])
        self.assertIn("Cannot load plugin broken: RuntimeError: Oh no", logs.output[1])


class TestCLI(unittest.TestCase):
    def _main(self, config, *args):
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(Config, "load", return_value=config),
            mock.patch.object(sys, "argv", ["mq", *args]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = cli.main()
        return code, out.getvalue() + err.getvalue()

    def test_agent_is_opt_in(self):
        code, output = self._main(Config(), "--help")
        self.assertEqual(0, code)
        self.assertNotIn("agent", output)
        self.assertNotIn("AI", output)
        with self.assertLogs(log, "ERROR") as logs:
            self.assertEqual(250, self._main(Config(), "agent")[0])
        self.assertIn("To enable it", logs.output[1])

        self.assertIn("agent", self._main(AGENT, "--help")[1])

    def test_agent_code_is_not_imported(self):
        code = (
            "import sys\n"
            "from monoqueue import cli, tui\n"
            "from monoqueue.config import Config\n"
            "cli.plugin_commands(Config())\n"
            "tui.bind([])\n"
            "sys.exit(any(m.startswith('monoqueue.agent') for m in sys.modules))\n"
        )
        subprocess.run([sys.executable, "-c", code], check=True)

    def test_plugin_commands(self):
        with _install(fake=Fake), self.assertLogs(log, "WARNING") as logs:
            commands = cli.plugin_commands(_config("fake"))
        self.assertEqual(["fake"], list(commands))
        self.assertEqual(2, commands["fake"].run(["a", "b"]))
        self.assertIn("not available to Fake: up", logs.output[0])

    def test_builtin_commands_do_not_load_plugins(self):
        with (
            mock.patch.object(cli, "load_plugins", side_effect=AssertionError),
            mock.patch.object(cli, "cmd_up", return_value=0) as up,
        ):
            self.assertEqual(0, self._main(AGENT, "up", "tabs")[0])
        up.assert_called_once_with("tabs")


class TestTUI(unittest.TestCase):
    def _ui(self, *loaded):
        mq = Monoqueue(Config())
        mq.put(URL, {"title": "A"})
        mq._score()
        with (
            mock.patch.object(tui, "Monoqueue", return_value=mq),
            mock.patch.object(mq, "load"),
        ):
            return tui.UI(mock.Mock(), plugins=loaded)

    def test_agent_is_opt_in(self):
        ui = self._ui()
        self.assertEqual({}, ui.keys)
        self.assertEqual(
            "(O)pen (N)ext (P)rev | Defer (1)(2)(3)... | (Q)uit", ui.options
        )
        for key in "tTaAiIrR":
            ui.do_operation(key)  # Does nothing.
        self.assertIsNone(ui.message)

        ui = self._ui(AgentPlugin(AGENT))
        self.assertEqual(set("tTaAiIrR"), set(ui.keys))
        self.assertIn("| (T)riage (A)gent (I)ssue (R)ules |", ui.options)

    def test_key_conflicts(self):
        with self.assertLogs(log, "WARNING") as logs:
            keys, labels = tui.bind([Fake(None), AgentPlugin(AGENT)])
        self.assertEqual("(T)ap", keys["t"].label)  # The first plugin wins.
        self.assertEqual("(A)gent", keys["a"].label)
        self.assertNotIn("q", keys)  # Built-in keys always win.
        self.assertEqual(["(Z)ap (T)ap", "(A)gent (I)ssue (R)ules"], labels)
        self.assertEqual(2, len(logs.output))

    def test_actions(self):
        with self.assertLogs(log, "WARNING"):
            ui = self._ui(Fake(None))
        ui.do_operation("z")
        self.assertEqual(f"Zapped {URL}", ui.message)
        ui.do_operation("t")  # An action that fails.
        self.assertEqual("Failed: division by zero", ui.message)

    def test_notes(self):
        ui = self._ui(AgentPlugin(AGENT))
        self.assertEqual([], ui.plugin_notes())
        # Other tools may write triage metadata too, so allow omissions.
        ui.mq.metadata(URL)["triage"] = {"size": "S", "actor": "me"}
        self.assertEqual(
            ["Size S (under an hour); next action (me): None"], ui.plugin_notes()
        )
        ui.mq.metadata(URL)["triage"] = "nonsense"
        self.assertIn("AgentPlugin failed", ui.plugin_notes()[0])


if __name__ == "__main__":
    unittest.main()
