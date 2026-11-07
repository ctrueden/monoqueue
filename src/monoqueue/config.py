#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# config.py
# ------------------------------------------------------------------------

"""
Monoqueue configuration, from four files in ~/.config/monoqueue:

* rules.conf: the rules scoring action items. Each section is a group of
  rules (e.g. [deadlines]), and each entry within it a rule; the rules of
  all groups run in file order.
* sources.conf: the sources of action items. Each section is a source,
  whose handler (the kind of source) defaults to the section's name.
* settings.conf: everything else. [general] settings, [agent] defaults,
  and settings per action ([triage], [work], [promote], [tune]), which may
  override the [agent] defaults, e.g. a cheaper model for triage.
* secrets.conf: the secrets of sources (API keys, passwords), each in a
  section named for its source, and merged into it. Keep this file private.

All but secrets.conf are safe to share, e.g. as dotfiles.
"""

from __future__ import annotations

import configparser
import re
from collections.abc import Mapping
from pathlib import Path

from .log import log

CONFIG_DIR = Path("~/.config/monoqueue").expanduser()

# A comment ending a config line: a # with whitespace on both sides, so that
# values such as "#tag" and "https://example.com/#/route" are left intact.
_EOL_COMMENT = re.compile("\\s+#(\\s.*)?$")

Sections = dict[str, dict[str, str]]


def read_config(path: Path) -> configparser.ConfigParser:
    """
    Read a config file, stripping comments that end a line.

    NB: configparser's own inline_comment_prefixes is not used, since it
    would also strip values beginning with #, and would treat ; as a
    comment, which rules may use.
    """
    config = configparser.ConfigParser()
    config.read(path)
    for section in config.sections():
        for key, value in config.items(section, raw=True):
            stripped = _EOL_COMMENT.sub("", value)
            if stripped != value:
                config.set(section, key, stripped)
    return config


def _sections(config: Mapping) -> Sections:
    return {
        name: dict(section) for name, section in config.items() if name != "DEFAULT"
    }


class Config:
    """
    The configuration of a monoqueue: its rules, sources, and settings.
    """

    def __init__(
        self,
        rules: Sections = None,
        sources: Sections = None,
        settings: Sections = None,
        rules_path: Path | None = None,
    ):
        self.rules = rules or {}
        self.sources = sources or {}
        self.settings = settings or {}
        self.rules_path = rules_path

    @staticmethod
    def load(config_dir: Path = CONFIG_DIR) -> Config:
        rules_path = config_dir / "rules.conf"
        sources = _sections(read_config(config_dir / "sources.conf"))
        secrets_path = config_dir / "secrets.conf"
        if secrets_path.exists() and secrets_path.stat().st_mode & 0o077:
            log.warning("%s can be read by others; chmod 600 it", secrets_path)
        for name, secrets in _sections(read_config(secrets_path)).items():
            if name in sources:
                sources[name].update(secrets)
            else:
                log.warning("%s: no source [%s]", secrets_path, name)
        return Config(
            rules=_sections(read_config(rules_path)),
            sources=sources,
            settings=_sections(read_config(config_dir / "settings.conf")),
            rules_path=rules_path,
        )

    def rule_list(self) -> list[tuple[str, str]]:
        """
        Get the rules, in order, as (expression, consequence) pairs.
        """
        result = []
        for group in self.rules.values():
            for name, rule in group.items():
                expression, arrow, consequence = rule.partition("->")
                if not arrow:
                    raise ValueError(f"Invalid rule {name}: {rule}")
                result.append((expression.strip(), consequence.strip()))
        return result

    def section(self, name: str) -> dict[str, str]:
        """
        Get the named settings section, or an empty one if there is none.
        """
        return self.settings.get(name, {})

    def action(self, name: str) -> dict[str, str]:
        """
        Get the settings for an action (e.g. triage): the general settings,
        then the agent defaults, then the action's own settings.
        """
        return {
            **self.section("general"),
            **self.section("agent"),
            **self.section(name),
        }
