#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# agent/plugin.py
# ------------------------------------------------------------------------

"""
The plugin that adds the agent features to the command line and the user
interface. Like any plugin, it is off unless enabled in settings.conf:

    [plugins]
    enable = agent
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from .. import agent
from ..plugins import Action, Command, Context, Plugin
from . import commands, promote


class AgentPlugin(Plugin):
    def commands(self) -> dict[str, Command]:
        return {
            "agent": Command(
                lambda args: commands.main(self.config, args),
                "have an AI agent help with action items",
            )
        }

    def actions(self) -> list[Action]:
        return [
            Action("tT", "(T)riage", _triage),
            Action("a", "(A)gent", _work),
            Action("A", "", _edit_and_work),
            Action("iI", "(I)ssue", _promote),
            Action("rR", "(R)ules", _tune),
        ]

    def notes(self, mq, url: str) -> list[str]:
        triaged = mq.metadata(url).get("triage")
        if not triaged:
            return []
        size = triaged.get("size")
        return [
            (
                f"Size {size} ({agent.SIZES.get(size, '?')}); "
                f"next action ({triaged.get('actor')}): {triaged.get('next_action')}"
            )
        ]


def _triage(ui: Context) -> None:
    """
    Triage the item in the background; the result appears once done.
    """
    log_path = Path("~/.cache/monoqueue/agent.log").expanduser()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a") as log_file:
        subprocess.Popen(
            [sys.executable, "-m", "monoqueue", "agent", "triage", ui.url],
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=log_file,
            start_new_session=True,
        )
    ui.show("Triaging in the background; the result will appear here")


def _work(ui: Context, edit: bool = False) -> None:
    """
    Work on the item with an agent.

    :param edit:
        Whether to edit the agent's prompt first.
    """
    args, cwd = agent.work_command(ui.mq, ui.url, agent.settings(ui.mq.config, "work"))
    ui.run(agent.edit_first(args) if edit else args, cwd, "agent")


def _edit_and_work(ui: Context) -> None:
    _work(ui, edit=True)


def _tune(ui: Context) -> None:
    """
    Adjust the rules with an agent, after saying in an editor what is
    wrong with the item's priority. The queue picks up rule changes.
    """
    args, cwd = agent.tune_command(ui.mq, ui.url, agent.settings(ui.mq.config, "tune"))
    ui.run(agent.edit_first(args), cwd, "rules")


def _promote(ui: Context) -> None:
    """
    Promote the item to a GitHub issue, on the terminal, since that
    involves reading and perhaps editing the drafted issue.
    """
    try:
        promote.check_promotable(ui.mq, ui.url)
    except ValueError as e:
        ui.show(f"Cannot promote: {e}")
        return
    with ui.suspended():
        print(f"{ui.url}\n{ui.mq.title(ui.url)}\n")
        try:
            why = input("Why do you care about this? (optional) ").strip()
            issue_url = promote.interact(ui.mq, ui.url, why)
        except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001
            issue_url = None
            print(f"\nNot promoted: {e}")
        ui.mq.save_metadata()
        input("\nPress Enter to return to the queue...")
    if issue_url:
        ui.jump_to(issue_url)
