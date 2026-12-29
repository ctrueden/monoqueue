#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# plugins.py
# ------------------------------------------------------------------------

"""
Plugins, found via Python entry points, so that any installed package can
provide them. Monoqueue's own are declared the same way, in pyproject.toml.

There are three entry point groups:

* monoqueue.sources: functions fetching the action items of a kind of
  source, each named for the handler it provides; see source_handler.
* monoqueue.readers: functions getting the full text of an item's page from
  such a source, named for the same handler; see source_reader.
* monoqueue.plugins: subclasses of Plugin, adding features to the command
  line and the user interface.

Installing a package only makes its plugins available. They do nothing, and
are not even imported, until the configuration names them: for a source, as
the handler of a section of sources.conf; for a plugin, in settings.conf:

    [plugins]
    enable = agent, another
"""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from .config import Config
from .log import log

if TYPE_CHECKING:
    from . import Monoqueue

SOURCES = "monoqueue.sources"
READERS = "monoqueue.readers"
PLUGINS = "monoqueue.plugins"


@dataclass(frozen=True)
class Command:
    """
    A command of the mq command line tool.
    """

    run: Callable[[list[str]], int | None]
    """Runs the command with its arguments, returning its exit code."""

    help: str
    """What the command does, in a few words."""


@dataclass(frozen=True)
class Action:
    """
    Something to do with the current action item, at the press of a key in
    the user interface.
    """

    keys: str
    """The characters that trigger the action, e.g. "tT"."""

    label: str
    """How to list it among the options, e.g. "(T)riage"; empty to not."""

    run: Callable[[Context], None]


class Context(Protocol):
    """
    What an Action can see and do in the user interface.
    """

    mq: Monoqueue
    url: str
    """The current action item."""

    def show(self, message: str) -> None:
        """Show a short message, until the next key press."""

    def jump_to(self, url: str) -> None:
        """Make the given item current, if it is active."""

    def suspended(self) -> AbstractContextManager[None]:
        """Leave the user interface for the plain terminal, for a while."""

    def run(self, args: list[str], cwd: Path | None = None, name: str = "mq") -> None:
        """
        Run an interactive program: in a new tmux window of the given name,
        if in tmux, so that the queue remains at hand; or else in place of
        the user interface until it exits.
        """


class Plugin:
    """
    Base class of plugins. Override whichever methods are of use.
    """

    def __init__(self, config: Config):
        self.config = config

    def commands(self) -> dict[str, Command]:
        """
        Get the commands to add to the mq command line tool, by name.
        """
        return {}

    def actions(self) -> list[Action]:
        """
        Get the actions to add to the user interface.
        """
        return []

    def notes(self, mq: Monoqueue, url: str) -> list[str]:
        """
        Get lines of text to show about an action item in the user
        interface. Called often, so be quick.
        """
        return []


def enabled(config: Config) -> list[str]:
    """
    Get the names of the plugins that the configuration enables, in order.
    """
    names = re.split("[,\\s]+", config.section("plugins").get("enable", ""))
    return list(dict.fromkeys(filter(None, names)))


def available() -> set[str]:
    """
    Get the names of the installed plugins, whether or not enabled.
    """
    return {ep.name for ep in entry_points(group=PLUGINS)}


def load_plugins(config: Config) -> list[Plugin]:
    """
    Load the enabled plugins. One that is missing or broken is skipped with
    a warning, so that it cannot break everything else.
    """
    plugins = []
    for name in enabled(config):
        ep = _find(PLUGINS, name)
        if ep is None:
            log.warning("No such plugin is installed: %s", name)
            continue
        try:
            plugins.append(ep.load()(config))
        except Exception as e:  # noqa: BLE001 - see above
            log.warning("Cannot load plugin %s: %s: %s", name, type(e).__name__, e)
    return plugins


def source_handler(name: str) -> Callable[[Any, dict[str, str]], None]:
    """
    Get the function that fetches the action items of a kind of source,
    given a monoqueue.Source to report them to, and the source's settings.
    """
    ep = _find(SOURCES, name)
    if ep is None:
        raise ValueError(f"Unsupported source type: {name}")
    return ep.load()


def source_reader(name: str) -> Callable[[str, dict[str, str]], str | None] | None:
    """
    Get the function that gets the full text of a page from a kind of source,
    given its URL and the source's settings, or None if there is none. The
    function returns None if the URL is not one of that source's.
    """
    ep = _find(READERS, name)
    return ep.load() if ep else None


def _find(group: str, name: str) -> EntryPoint | None:
    found = list(entry_points(group=group, name=name))
    # Our own come first, so that other packages cannot replace them unnoticed.
    found.sort(key=lambda ep: ep.dist is None or ep.dist.name != "monoqueue")
    return found[0] if found else None
