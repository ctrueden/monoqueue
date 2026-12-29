#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# agent/commands.py
# ------------------------------------------------------------------------

"""
The mq agent command, with a subcommand per thing an agent can do.
"""

import argparse
import subprocess

from .. import Monoqueue, agent
from ..config import Config
from ..log import log
from . import promote


def main(config: Config, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="mq agent", description="Have an AI agent help with action items."
    )
    commands = parser.add_subparsers(metavar="<command>", required=True)

    p = commands.add_parser("triage", help="estimate items' size and next action")
    p.add_argument("urls", metavar="url", nargs="+")
    p.set_defaults(run=_triage)

    p = commands.add_parser("work", help="work on an item interactively")
    p.add_argument("url")
    p.add_argument("--edit", action="store_true", help="edit the agent's prompt first")
    p.set_defaults(run=_work)

    p = commands.add_parser(
        "promote", help="create a GitHub issue for an item, and link the item into it"
    )
    p.add_argument("url")
    p.add_argument("--repo", metavar="owner/name", help="where to create the issue")
    p.add_argument("--why", default="", help="why you care about it")
    p.add_argument("--yes", action="store_true", help="create it without asking")
    p.set_defaults(run=_promote)

    p = commands.add_parser(
        "tune", help="adjust the rules, starting from a misprioritized item"
    )
    p.add_argument("url")
    p.add_argument("--edit", action="store_true", help="edit the agent's prompt first")
    p.set_defaults(run=_tune)

    args = parser.parse_args(argv)
    mq = Monoqueue(config)
    mq.load()
    return args.run(mq, args)


def _triage(mq, args) -> int:
    failed = False
    for url in args.urls:
        url = mq.normalize(url)
        if mq.item(url) is None:
            log.warning("Not in the queue: %s", url)
        log.info("Triaging %s...", url)
        try:
            result = agent.triage(mq, url, agent.settings(mq.config, "triage"))
        except Exception as e:  # noqa: BLE001 - report and move on to the next URL
            log.error("Cannot triage %s: %s", url, e)
            failed = True
            continue
        print(
            f"{url}\n  {result['size']}, {result['actor']}: {result['next_action']}\n  {result['summary']}"
        )
        mq.save_metadata()
    return 1 if failed else 0


def _work(mq, args) -> int:
    config = agent.settings(mq.config, "work")
    return _run(*agent.work_command(mq, mq.normalize(args.url), config), args.edit)


def _tune(mq, args) -> int:
    config = agent.settings(mq.config, "tune")
    return _run(*agent.tune_command(mq, mq.normalize(args.url), config), args.edit)


def _run(command, cwd, edit) -> int:
    if edit:
        command = agent.edit_first(command)
    return subprocess.run(command, cwd=cwd, check=False).returncode


def _promote(mq, args) -> int:
    issue_url = promote.interact(mq, args.url, args.why, args.repo, args.yes)
    mq.save_metadata()
    return 0 if issue_url else 1
