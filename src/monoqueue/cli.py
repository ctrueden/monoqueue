#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# cli.py
# ------------------------------------------------------------------------

"""
The monoqueue command line tool.
"""

import sys
from pprint import pprint

from . import Monoqueue
from .config import Config
from .log import log, setup_logging
from .plugins import Command, available, load_plugins


def cmd_info(*args):
    if len(args) == 0:
        log.error("Please specify at least one term to match.")
        return 3

    mq = Monoqueue()
    mq.load()
    ranks = mq.ranks()
    for url in mq.urls(active_only=False):
        if any(arg for arg in args if arg in url):
            metadata = mq.metadata(url)
            impact = mq.impact(url)
            item = mq.item(url)

            rank = f"{ranks[url]} of {len(ranks)}" if url in ranks else "inactive"
            print(f"[{url}] (rank {rank})")

            if metadata:
                pprint(metadata)
            else:
                print("<No local metadata>")

            if impact:
                pprint(impact.rules)
                print(f"Impact score: {impact.value:.1f}")
            else:
                print("<No computed impact>")

            if item:
                pprint(item)
            else:
                print("<No action item data>")

    return 0


def cmd_ls(*args):
    html = "--html" in args

    if html:
        raise RuntimeError("HTML export is not implemented yet")

    mq = Monoqueue()
    mq.load()
    ranks = mq.ranks()
    w = len(str(len(ranks)))
    for url in mq.query(*args):
        impact = mq.impact(url)
        print(f"{ranks[url]:>{w}} [{impact.value:.1f}] -- {url} -- {mq.title(url)}")

    return 0


def cmd_link(*args):
    if len(args) != 2:
        log.error("Usage: mq link <url> <target-url>")
        return 3

    mq = Monoqueue()
    mq.load()
    print(mq.link(args[0], args[1]))
    mq.save_metadata()
    return 0


def cmd_ui(*args):
    # Note: Imported only when used, since curses is not available everywhere.
    from . import tui

    tui.main(*args)
    return 0


DEFAULT_UP_WAIT = 600  # 10 minutes


def cmd_up(*args):
    args = list(args)
    wait = DEFAULT_UP_WAIT
    if "--wait" in args:
        i = args.index("--wait")
        wait = float(args[i + 1])
        del args[i : i + 2]

    mq = Monoqueue()

    # TODO: Is this too hacky? Think about it.
    mq.progress = lambda more: print(".", flush=True, end="" if more else None)

    try:
        mq.update(args or None, wait=wait)
    except TimeoutError:
        log.error("Another update is still running after %g seconds; giving up.", wait)
        return 75  # EX_TEMPFAIL

    return 0


COMMANDS = {
    "info": Command(lambda args: cmd_info(*args), "show details of action items"),
    "link": Command(
        lambda args: cmd_link(*args),
        "link an item into another, e.g. a tab into an issue",
    ),
    "ls": Command(lambda args: cmd_ls(*args), "list action items by impact score"),
    "ui": Command(lambda args: cmd_ui(*args), "launch the interactive user interface"),
    "up": Command(
        lambda args: cmd_up(*args), "update the queue from all sources, or those given"
    ),
}


def plugin_commands(config: Config) -> dict[str, Command]:
    """
    Get the commands of enabled plugins. Built-in commands take precedence,
    then those of earlier plugins.
    """
    commands = {}
    for plugin in load_plugins(config):
        try:
            provided = plugin.commands()
        except Exception as e:  # noqa: BLE001 - keep running without them
            log.warning("No commands from %s: %s", type(plugin).__name__, e)
            continue
        for name, command in provided.items():
            if name in COMMANDS or name in commands:
                log.warning(
                    "Command already in use, so not available to %s: %s",
                    type(plugin).__name__,
                    name,
                )
            else:
                commands[name] = command
    return commands


def usage() -> str:
    commands = COMMANDS | plugin_commands(Config.load())
    w = max(map(len, commands))
    lines = [f"  {name:<{w}}  {c.help}" for name, c in sorted(commands.items())]
    return "\n".join(["Usage: mq <command> [<args>]", "", "Commands:", *lines, ""])


def main():
    setup_logging()

    args = sys.argv[1:]
    if not args:
        sys.stderr.write(usage())
        return 1

    name, *args = args
    if name in ("-h", "--help", "help"):
        sys.stdout.write(usage())
        return 0

    # Note: Plugins are loaded only if needed, so a bad one cannot stop mq up.
    command = COMMANDS.get(name) or plugin_commands(Config.load()).get(name)
    if command is None:
        log.error("Invalid command: %s", name)
        if name in available():
            log.error(
                "There is a plugin of that name. To enable it, add it to "
                "'enable' in the [plugins] section of settings.conf."
            )
        sys.stderr.write(usage())
        return 250
    return command.run(args) or 0
