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
* settings.conf: everything else, e.g. [general] settings.
* secrets.conf: the secrets of sources (API keys, passwords), each in a
  section named for its source, and merged into it. Keep this file private.

All but secrets.conf are safe to share, e.g. as dotfiles.

Monoqueue 1.x used one file, ~/.config/monoqueue.conf; see migrate.
"""

from __future__ import annotations

import configparser
import re
import tempfile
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
        migrate(config_dir)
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


def _convert_github_query(query: str) -> dict[str, str]:
    """
    Convert the search query of a monoqueue 1.x GitHub source into orgs and
    users options. Other terms had no effect in later 1.x versions either.
    """
    names = {"org": [], "user": []}
    ignored = []
    for term in query.replace("+", " ").split():
        kind, _, name = term.partition(":")
        if kind in names and name:
            names[kind].append(name)
        elif term != "is:open":  # Always implied.
            ignored.append(term)
    if ignored:
        log.warning("Dropped unsupported GitHub query terms: %s", " ".join(ignored))
    return {f"{kind}s": ", ".join(found) for kind, found in names.items() if found}


def migrate(config_dir: Path = CONFIG_DIR) -> None:
    """
    Convert the single config file of monoqueue 1.x, if there is one beside
    config_dir (e.g. ~/.config/monoqueue.conf), into the files of config_dir.
    Does nothing if config_dir already exists. The old file is left alone.
    """
    old_path = config_dir.with_name(f"{config_dir.name}.conf")
    if config_dir.exists() or not old_path.exists():
        return

    # Note: Values are copied raw, since reading the new files interpolates them.
    old = configparser.RawConfigParser()
    old.read(old_path)
    files = {
        name: configparser.RawConfigParser() for name in ("rules", "sources", "secrets")
    }
    for name in old.sections():
        section = dict(old[name])
        if name == "rules":
            # Monoqueue 1.x ignored entries not named rule*.
            files["rules"][name] = {
                k: v for k, v in section.items() if k.startswith("rule")
            }
        elif name != "scoring":  # Also ignored by 1.x.
            secrets = {k: section.pop(k) for k in ("token", "key") if k in section}
            if section.get("handler", name) == "github" and "query" in section:
                section.update(_convert_github_query(section.pop("query")))
            files["sources"][name] = section
            if secrets:
                files["secrets"][name] = secrets

    # Fill a temporary directory, then rename it, so that a failure or another
    # monoqueue process never leaves or sees a partial configuration.
    with tempfile.TemporaryDirectory(
        dir=config_dir.parent, prefix=f".{config_dir.name}-"
    ) as tmp:
        new_dir = Path(tmp) / config_dir.name
        new_dir.mkdir()
        for name, config in files.items():
            path = new_dir / f"{name}.conf"
            path.touch(mode=0o600 if name == "secrets" else 0o644)
            with path.open("w") as f:
                config.write(f)
        try:
            new_dir.rename(config_dir)
        except OSError:
            if config_dir.exists():
                return  # Another process converted it first.
            raise

    log.warning(
        "Converted %s, from monoqueue 1.x, into rules.conf, sources.conf, and "
        "secrets.conf in %s. Comments were not kept, so copy over any you want; "
        "then delete the old file, which is no longer read and may hold secrets.",
        old_path,
        config_dir,
    )
