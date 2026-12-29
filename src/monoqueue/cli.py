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

import argparse
import datetime
import json
import sys
from pprint import pprint

from . import Monoqueue, time
from .config import Config
from .log import log, setup_logging
from .plugins import Command, available, load_plugins


def _parser(name: str, description: str) -> argparse.ArgumentParser:
    return argparse.ArgumentParser(prog=f"mq {name}", description=description)


def _load() -> Monoqueue:
    mq = Monoqueue()
    mq.load()
    return mq


def _find(mq: Monoqueue, url: str) -> str | None:
    """
    Get the URL of an item in the queue, or None, with an error, if absent.
    """
    found = mq.resolve(url)
    if mq.item(found) is not None:
        return found
    log.error("Not in the queue: %s", url)
    return None


def _print_json(data) -> None:
    print(json.dumps(data, indent=2))


def cmd_info(*args):
    parser = _parser("info", "Show all details of action items.")
    parser.add_argument(
        "terms", nargs="+", metavar="term", help="an item's URL, or any part of URLs"
    )
    parser.add_argument("--json", action="store_true", help="output JSON")
    args = parser.parse_args(args)

    mq = _load()
    ranks = mq.ranks()
    everything = mq.urls(active_only=False)
    found = set()
    missing = False
    for term in args.terms:
        # Note: A full URL means just that item: .../issues/4, but not .../issues/40.
        if _is_url(term):
            matches = {mq.resolve(term)} & mq.items.keys()
        else:
            matches = {url for url in everything if term in url}
        if not matches:
            log.error("Not in the queue: %s", term)
            missing = True
        found |= matches
    code = 1 if missing else 0
    urls = [url for url in everything if url in found]
    if args.json:
        _print_json([{"rank": ranks.get(u), **mq.record(u, full=True)} for u in urls])
        return code

    for url in urls:
        rank = f"{ranks[url]} of {len(ranks)}" if url in ranks else "inactive"
        print(f"[{url}] (rank {rank})")
        pprint(mq.metadata(url) or "<No local metadata>")
        impact = mq.impact(url)
        pprint(impact.rules)
        print(f"Impact score: {impact.value:.1f}")
        pprint(mq.item(url))
    return code


def _is_url(term: str) -> bool:
    return "://" in term or term.startswith(("mid:", "monoqueue:"))


def cmd_ls(*args):
    parser = _parser("ls", "List action items by impact score.")
    parser.add_argument(
        "terms",
        nargs="*",
        metavar="term",
        help="text that items must contain, in their URL, title, or issue body",
    )
    parser.add_argument(
        "--where",
        metavar="expr",
        help="an expression that must be true of items, in the language of rules, "
        "e.g. 'issue/comments > 5'",
    )
    parser.add_argument(
        "--limit", type=_count, metavar="n", help="list at most this many items"
    )
    parser.add_argument("--all", action="store_true", help="include deferred items")
    parser.add_argument("--json", action="store_true", help="output JSON")
    args = parser.parse_args(args)

    mq = _load()
    try:
        urls = mq.query(
            *args.terms, where=args.where, limit=args.limit, active_only=not args.all
        )
    except (SyntaxError, TypeError, ValueError, ArithmeticError) as e:
        if args.where is None:
            raise
        log.error("Cannot evaluate --where: %s", e)
        return 2

    ranks = mq.ranks()
    if args.json:
        _print_json([{"rank": ranks.get(url), **mq.record(url)} for url in urls])
        return 0
    w = len(str(len(ranks)))
    for url in urls:
        rank = ranks.get(url, "-")
        print(f"{rank:>{w}} [{mq.impact(url).value:.1f}] -- {url} -- {mq.title(url)}")
    return 0


def _count(s: str) -> int:
    n = int(s)
    if n < 0:
        raise ValueError("Negative count")
    return n


def cmd_read(*args):
    parser = _parser(
        "read",
        "Show the full text of a page, such as a forum topic, from its source. "
        "It need not be in the queue.",
    )
    parser.add_argument("url")
    args = parser.parse_args(args)

    mq = Monoqueue()
    try:
        text = mq.read(args.url)
    except Exception as e:  # noqa: BLE001 - whatever the source's reader raises
        log.error("Cannot read %s: %s", args.url, e)
        return 1
    if text is None:
        log.error("No configured source can read this: %s", args.url)
        return 2
    print(text)
    return 0


def cmd_annotate(*args):
    parser = _parser(
        "annotate",
        "Record something about an action item, which rules can see as meta/<key>.",
    )
    parser.add_argument("url")
    parser.add_argument("key", help="what to call it, e.g. note")
    parser.add_argument(
        "value", help="a JSON value, '-' to read one from stdin, or null to remove it"
    )
    parser.add_argument(
        "--stamp",
        action="store_true",
        help="add the time now to the value, a JSON object, as its 'at' field",
    )
    args = parser.parse_args(args)

    try:
        value = json.loads(sys.stdin.read() if args.value == "-" else args.value)
    except ValueError as e:
        log.error("Not a JSON value (strings need double quotes): %s", e)
        return 2
    if args.stamp:
        if not isinstance(value, dict):
            log.error("Only a JSON object can have a timestamp")
            return 2
        value["at"] = time.string(time.now())
    mq = _load()
    url = _find(mq, args.url)
    if url is None:
        return 1
    try:
        mq.annotate(url, args.key, value)
    except ValueError as e:
        log.error("%s", e)
        return 2
    mq.save_metadata()
    return 0


def cmd_defer(*args):
    parser = _parser(
        "defer", "Hide an action item for a while, or until something happens to it."
    )
    parser.add_argument("url")
    parser.add_argument(
        "until",
        type=_until,
        help="a number of days (0 to stop deferring), or a date or time, "
        "e.g. 2027-01-15",
    )
    args = parser.parse_args(args)

    mq = _load()
    url = _find(mq, args.url)
    if url is None:
        return 1
    mq.defer(url, args.until)
    mq.save_metadata()
    return 0


def _until(s: str) -> datetime.datetime:
    if s.isdecimal():
        return time.days_later(int(s))
    # Note: Unlike timestamps from sources, those typed by people are local.
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone()


def cmd_link(*args):
    parser = _parser(
        "link", "Link an action item into another, so that they become one item."
    )
    parser.add_argument("url")
    parser.add_argument("target", help="the URL of the item to link it into")
    args = parser.parse_args(args)

    mq = _load()
    try:
        print(mq.link(args.url, args.target))
    except ValueError as e:
        log.error("%s", e)
        return 2
    mq.save_metadata()
    return 0


def cmd_unlink(*args):
    parser = _parser("unlink", "Undo a link, so that the items are separate again.")
    parser.add_argument("url", help="the URL that was linked into another item")
    args = parser.parse_args(args)

    mq = _load()
    try:
        print(mq.unlink(args.url))
    except ValueError as e:
        log.error("%s", e)
        links = mq.metadata(args.url).get("links")
        if links:
            log.error("But these are linked into it: %s", ", ".join(links))
        return 1
    mq.save_metadata()
    return 0


def cmd_ui(*args):
    _parser("ui", "Launch the interactive user interface.").parse_args(args)

    # Note: Imported only when used, since curses is not available everywhere.
    from . import tui

    tui.main()
    return 0


def cmd_up(*args):
    parser = _parser("up", "Update the queue from its sources.")
    parser.add_argument(
        "sources", nargs="*", metavar="source", help="sources to update (default: all)"
    )
    parser.add_argument(
        "--wait",
        type=float,
        default=600,
        metavar="seconds",
        help="how long to wait for another update to finish (default: %(default)s)",
    )
    args = parser.parse_args(args)

    mq = Monoqueue()

    # TODO: Is this too hacky? Think about it.
    mq.progress = lambda more: print(".", flush=True, end="" if more else None)

    try:
        mq.update(args.sources or None, wait=args.wait)
    except TimeoutError:
        log.error(
            "Another update is still running after %g seconds; giving up.", args.wait
        )
        return 75  # EX_TEMPFAIL
    return 0


COMMANDS = {
    "annotate": Command(
        lambda args: cmd_annotate(*args), "record something about an item, for rules"
    ),
    "defer": Command(lambda args: cmd_defer(*args), "hide an item for a while"),
    "info": Command(lambda args: cmd_info(*args), "show details of action items"),
    "link": Command(
        lambda args: cmd_link(*args),
        "link an item into another, e.g. a tab into an issue",
    ),
    "ls": Command(lambda args: cmd_ls(*args), "list action items by impact score"),
    "read": Command(
        lambda args: cmd_read(*args), "show the full text of e.g. a forum topic"
    ),
    "ui": Command(lambda args: cmd_ui(*args), "launch the interactive user interface"),
    "unlink": Command(lambda args: cmd_unlink(*args), "undo a link"),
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
