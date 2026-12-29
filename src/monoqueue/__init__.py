#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# __init__.py
# ------------------------------------------------------------------------

"""
The monoqueue data structure with core business logic.
"""

from __future__ import annotations

import datetime
import json
import os
import traceback
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import time, urls
from .config import Config, read_config  # noqa: F401
from .lock import lock, write_json
from .log import log
from .parse import evaluate
from .plugins import source_handler, source_reader


def merge_item(item: dict[str, Any], data: dict[str, Any]) -> None:
    """
    Merge data about an action item into the item.

    The earliest created timestamp, the latest updated timestamp, and the
    first title win; other fields from data replace those of the item.
    """
    data = dict(data)
    for key, pick in (("created", min), ("updated", max)):
        if item.get(key) and data.get(key):
            data[key] = pick(item[key], data[key], key=time.str2dt)
    if item.get("title"):
        data.pop("title", None)
    item.update(data)


class Source:
    """
    Collects the action items of one source during an update.

    Source handlers receive one of these, and call its put method to
    report action items, just like Monoqueue.put. When the handler
    succeeds, the items are saved to the source's own file, which is then
    merged with the other sources' files into the queue. When it fails,
    that source's file from its last success remains in use.
    """

    def __init__(self, mq: Monoqueue, name: str):
        self.mq = mq
        self.name = name
        self.items: dict[str, dict[str, Any]] = {}
        self.progress = mq.progress

    def normalize(self, url: str) -> str:
        return self.mq.normalize(url)

    def put(self, url: str, data: dict[str, Any], weak: bool = False) -> str:
        """
        Report information about an action item; see Monoqueue.put.
        """
        url = self.normalize(url)
        item = self.items.setdefault(url, {"weak": True} if weak else {})
        if not weak:
            item.pop("weak", None)
        merge_item(item, data)
        return url


DATA_DIR = Path("~/.local/share/monoqueue").expanduser()


# Metadata with a meaning of its own, changed only by defer and link.
_MANAGED_METADATA = {"deferred_at", "deferred_until", "linked_to", "links"}


class ImpactScore:
    def __init__(self, value, rules):
        self.value = value
        self.rules = rules


class Monoqueue:
    """
    A queue of action items, gathered from sources, and ranked by rules.

    Its items come from its sources, and are replaced by each update. Its
    metadata is what we know about items locally, such as deferrals, links
    between items, and annotations by other tools; it outlives updates.
    Nothing here changes the sources themselves.
    """

    def __init__(self, config: Config | None = None, data_dir: Path = DATA_DIR):
        """
        :param config:
            The Config to use; by default, the user's configuration.
        :param data_dir:
            The directory where the queue is stored.
        """
        self.config = config = config or Config.load()
        self.items = {}
        self._impact = {}
        self._metadata = {}
        self._dirty_metadata = set()
        self.progress = None
        self.data_dir = data_dir

        self.rules = config.rule_list()
        log.debug("Parsed %d rules", len(self.rules))

        # Discourse forums need special URL normalization.
        self.discourse_hosts = set(urls.DISCOURSE_HOSTS)
        for section, section_config in config.sources.items():
            if section_config.get("handler") == "discourse":
                baseurl = section_config.get("baseurl", f"https://{section}")
                self.discourse_hosts.add(urlsplit(baseurl).netloc.lower())

    @property
    def items_path(self) -> Path:
        return self.data_dir / "items.json"

    @property
    def metadata_path(self) -> Path:
        return self.data_dir / "metadata.json"

    @property
    def sources_dir(self) -> Path:
        return self.data_dir / "sources"

    @property
    def status_path(self) -> Path:
        return self.data_dir / "status"

    def load(self) -> None:
        """
        Load the queue's action items and metadata from disk.
        """
        self.items = self._load(self.items_path)
        self._load_metadata()
        self._apply_links()
        self._score()

    def reload_metadata(self) -> None:
        """
        Reload metadata from disk, to see changes by other processes (e.g.
        a triage running in the background), keeping unsaved changes.
        """
        old = self._metadata
        self._metadata = self._merged_metadata()
        changed = {
            url
            for url in self._metadata.keys() | old.keys()
            if self._metadata.get(url) != old.get(url)
        }
        # NB: Rescore only what changed, since scoring everything is slow.
        changed |= {
            self._metadata[url]["linked_to"]
            for url in changed
            if self._metadata.get(url, {}).get("linked_to")
        }
        self._apply_links()
        for url in changed:
            if url in self.items:
                self._score_item(url)

    def save_items(self) -> None:
        """
        Save the action items to disk.
        """
        write_json(self.items, self.items_path)

    def save_metadata(self) -> None:
        """
        Save changed metadata to disk, and update the status file to match.

        Metadata may be changed by several monoqueue processes at once
        (e.g. two UI sessions), so only metadata changed by this process
        is written, merged with what is on disk; other processes' changes
        are then visible to this one too.
        """
        with lock(self.data_dir / "metadata.json.lock"):
            self._metadata = self._merged_metadata()
            write_json(self._metadata, self.metadata_path)
        self._dirty_metadata.clear()
        if self.items:
            self.save_status()

    def summary(self) -> dict[str, int]:
        """
        Summarize the queue: the number of active alerts (e.g. failing
        sources), active items due within a day or overdue, and all
        active items.
        """
        urls = self.urls()
        return {
            "alerts": sum(1 for url in urls if self.items[url].get("alert")),
            "due": sum(
                1
                for url in urls
                if self.items[url].get("seconds_until_due", float("inf")) < 86400
            ),
            "active": len(urls),
        }

    def save_status(self) -> None:
        """
        Write the queue's summary to a one-line status file, for display
        by status bars (e.g. byobu) without the cost of loading the queue:

            <alerts> <due> <active> <updated>

        where <updated> is when the queue was last updated, in seconds since
        the epoch, so readers can tell when updates have stopped running.
        """
        try:
            updated = self.items_path.stat().st_mtime
        except OSError:
            updated = 0
        s = self.summary()
        path = self.status_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(f"{s['alerts']} {s['due']} {s['active']} {int(updated)}\n")
        tmp.replace(path)

    def _load_metadata(self) -> None:
        """
        Load metadata from disk, discarding unsaved changes.
        """
        self._dirty_metadata.clear()
        self._metadata = self._merged_metadata()

    def _merged_metadata(self) -> dict[str, Any]:
        """
        Get the metadata on disk, plus our unsaved changes.
        """
        metadata = {}
        for url, entry in self._load(self.metadata_path).items():
            # Metadata from older versions may be keyed by unnormalized URLs.
            metadata.setdefault(self.normalize(url), {}).update(entry)
        for url in self._dirty_metadata:
            metadata[url] = self._metadata[url]
        return metadata

    def urls(self, active_only=True) -> list[str]:
        """
        Get the list of action item URLs, ordered by impact score,
        except that alerts (e.g. failing sources) always come first.
        """
        urls = []
        urls.extend(
            (url for url in self.items if self.active(url))
            if active_only
            else self.items
        )
        urls.sort(
            key=lambda url: (
                bool(self.items[url].get("alert")),
                self.impact(url).value,
            ),
            reverse=True,
        )
        return urls

    def ranks(self) -> dict[str, int]:
        """
        Get the rank of each active action item, starting from 1.
        """
        return {url: i for i, url in enumerate(self.urls(), start=1)}

    def query(
        self,
        *terms: str,
        where: str | None = None,
        limit: int | None = None,
        active_only: bool = True,
    ) -> list[str]:
        """
        Get the URLs of matching action items, ordered by impact score.

        :param terms:
            Text that items must all contain, in any case, in their URL,
            title, or issue body.
        :param where:
            An expression that must be true of items, in the language of
            rules, e.g. 'meta/triage/size == "S"'.
        :param limit:
            The most items to return.
        :param active_only:
            Whether to skip items that are deferred.
        """
        urls = [
            url
            for url in self.urls(active_only)
            if all(self._contains(url, term) for term in terms)
            and (where is None or evaluate(where, self._info(url)))
        ]
        return urls[:limit]

    def record(self, url: str, full: bool = False) -> dict[str, Any]:
        """
        Get the essentials of an action item, in a form suitable for JSON.
        The fields are always the same, with None for whatever is unknown.

        :param full:
            Whether to include the rules that applied to the item, and all
            of its data, as found in its sources.
        """
        item = self.items[url]
        impact = self.impact(url)
        record = {
            "url": url,
            "title": self.title(url),
            "link": self.open_url(url),
            "score": impact.value if impact else None,
            "active": self.active(url),
            "sources": item.get("sources", []),
            "created": item.get("created"),
            "updated": item.get("updated"),
            "due": item.get("due"),
            "public": item.get("public"),
            "meta": self.metadata(url),
        }
        if full:
            record["rules"] = impact.rules if impact else []
            record["item"] = item
        return record

    def _info(self, url: str) -> dict[str, Any]:
        """
        Get what expressions can see: an item's data, and its metadata as
        meta, e.g. meta/triage/size.
        """
        meta = self._metadata.get(url)
        return {**self.items[url], "meta": meta} if meta else self.items[url]

    def _contains(self, url: str, term: str) -> bool:
        body = (self.items[url].get("issue") or {}).get("body")
        term = term.lower()
        return any(term in (s or "").lower() for s in (url, self.title(url), body))

    def reload_rules(self, config: Config | None = None) -> None:
        """
        Reload the rules, e.g. after editing them, and rescore everything.
        """
        fresh = config or Config.load()
        self.config.rules = fresh.rules
        self.rules = self.config.rule_list()
        self._score()

    def sources(self) -> list[str]:
        """
        Get the names of the configured sources, in configuration order.
        """
        return list(self.config.sources)

    def update(
        self, sources: list[str] | None = None, wait: float | None = None
    ) -> None:
        """
        Update the queue from its sources, and save it. Only one process
        may do so at a time: e.g. a quick update of one source could
        otherwise overlap a long full update.

        Each source is fetched separately, and its items saved to its own
        file beneath sources_dir. A source that fails keeps the items
        from its last success, and gets an alert item describing the
        failure. Then the items of all sources are merged into the queue.

        :param sources:
            Names of the sources to fetch, or None to fetch all of them.
            Either way, the items of all sources are merged.
        :param wait:
            Seconds to wait for another process's update to finish, or
            None to wait as long as it takes.
        :raise TimeoutError:
            If the other update is still running after that.
        """
        with lock(self.data_dir / "up.lock", timeout=wait):
            self._update(sources)

    def _update(self, sources: list[str] | None) -> None:
        for section in self.sources():
            if sources and section not in sources:
                continue
            self._update_source(section, self.config.sources[section])

        self.items = self._merge_sources()
        # Note: Saved before links apply, so that they can still be undone.
        self.save_items()
        # Deferrals and links may have changed while the sources updated.
        self._metadata = self._merged_metadata()
        self._apply_links()
        self._score()
        self.save_status()

    def read(self, url: str) -> str | None:
        """
        Get the full text of a page, such as a forum topic, from the source it
        belongs to, using that source's credentials. It need not be in the queue.

        :return:
            The text, or None if no configured source can read the URL.
        """
        url = self.normalize(url)
        for section, config in self.config.sources.items():
            reader = source_reader(config.get("handler", section))
            text = reader(url, {**config, "source": section}) if reader else None
            if text is not None:
                return text
        return None

    def _update_source(self, section: str, config) -> None:
        config["source"] = section
        handler = config.get("handler", section)
        log.info("Updating %s...", section)

        status_path = self.sources_dir / f"{section}.status.json"
        status = self._load(status_path)
        now = time.string(int(time.now().timestamp()))
        try:
            source = Source(self, section)
            source_handler(handler)(source, config)
        except Exception as e:  # noqa: BLE001 - one failing source must not stop the rest
            log.error("Source %s failed: %s", section, e)
            if status.get("ok", True):
                status["failing_since"] = now
            status.update(
                {
                    "ok": False,
                    "last_attempt": now,
                    "error": f"{type(e).__name__}: {e}",
                    "traceback": traceback.format_exc(),
                }
            )
        else:
            log.debug("Source %s -> %d items", section, len(source.items))
            write_json(
                {"source": section, "fetched": now, "items": source.items},
                self.sources_dir / f"{section}.json",
            )
            status = {"ok": True, "last_attempt": now, "last_success": now}
        write_json(status, status_path)

    def _merge_sources(self) -> dict[str, dict[str, Any]]:
        """
        Merge the saved items of all configured sources, in configuration
        order. Weak items (which only annotate) are merged last, and only
        into items that some other source reported.
        """
        items = {}
        weak = []
        for name in self.sources():
            data = self._load(self.sources_dir / f"{name}.json")
            for url, item in data.get("items", {}).items():
                url = self.normalize(url)
                if item.get("weak"):
                    weak.append((name, url, item))
                    continue
                merged = items.setdefault(url, {})
                merge_item(merged, item)
                merged.setdefault("sources", []).append(name)

            status = self._load(self.sources_dir / f"{name}.status.json")
            if status and not status.get("ok", True):
                items[f"monoqueue:source/{name}"] = self._failure_item(name, status)

        for name, url, item in weak:
            if url not in items:
                continue
            merge_item(items[url], {k: v for k, v in item.items() if k != "weak"})
            items[url]["sources"].append(name)

        return items

    @staticmethod
    def _failure_item(name: str, status: dict[str, Any]) -> dict[str, Any]:
        last_success = status.get("last_success")
        return {
            "title": f"Fix monoqueue source: {name}",
            "description": (
                f"{status.get('error')}\n\n"
                f"Failing since {status.get('failing_since')}; "
                f"last attempt {status.get('last_attempt')}; "
                f"last success {last_success or 'never'}.\n"
                + (
                    "Until it is fixed, the queue uses this source's items from its last success."
                    if last_success
                    else "This source has no items in the queue until it succeeds."
                )
                + f"\n\n{status.get('traceback', '')}"
            ),
            "created": status.get("failing_since"),
            "updated": status.get("failing_since"),
            "alert": True,
            "sources": ["monoqueue"],
        }

    def normalize(self, url: str) -> str:
        """
        Normalize the given URL, so that equivalent URLs compare equal.
        See monoqueue.urls.normalize for details.
        """
        return urls.normalize(url, self.discourse_hosts)

    def put(self, url: str, data: dict[str, Any], weak: bool = False) -> str:
        """
        Merge data from a source into the action item for the given URL.

        The URL is normalized first, so that equivalent URLs from different
        sources (e.g. a browser tab and a GitHub issue) become one item.
        When the item already exists, the earliest created timestamp,
        the latest updated timestamp, and the first title win.

        :param url:
            The URL of the action item.
        :param data:
            Information about the action item, such as title, created and
            updated timestamps, and source-specific details.
        :param weak:
            If True, only annotate an existing item; never create one.
        :return:
            The normalized URL.
        """
        url = self.normalize(url)
        if weak and url not in self.items:
            return url
        merge_item(self.items.setdefault(url, {}), data)
        return url

    def item(self, url: str) -> dict[str, Any] | None:
        """
        Get action item data for the given URL.

        This information is retrieved from remote sources,
        unlike mq.metadata(url), which is locally managed info.

        :param url:
            The URL of the action item data to retrieve.
        :return:
            Information relating to the action item, or None if no such item.
        """
        return self.items.get(url)

    def title(self, url: str) -> str:
        """
        Get the title to display for the given action item. Not every item
        has one: e.g. browser tabs sometimes sync without their titles.
        """
        return (self.items.get(url) or {}).get("title") or "(untitled)"

    def open_url(self, url: str) -> str:
        """
        Get the URL that opens the given action item, e.g. in a browser:
        its link, for items whose URL no browser opens (such as an email's
        mid: URL), or else the URL itself.
        """
        return (self.items.get(url) or {}).get("link") or url

    def metadata(self, url: str) -> dict[str, Any]:
        """
        Get metadata (e.g. deferrals) for the given URL.

        Unlike mq.item(url), metadata is managed locally
        rather than being retrieved from remote sources.

        :param url:
            The URL of the action item metadata to retrieve.
        :return:
            Metadata relating to the action item.
        """
        return self._metadata.setdefault(self.normalize(url), {})

    def mark_dirty(self, url: str) -> None:
        """
        Note that the given URL's metadata changed, so that save_metadata() saves it.
        """
        self._dirty_metadata.add(self.normalize(url))

    def resolve(self, url: str) -> str:
        """
        Get the URL of the action item that the given URL belongs to: its
        normalized form, or that of the item it is linked into.
        """
        url = self.normalize(url)
        return self._metadata.get(url, {}).get("linked_to") or url

    def annotate(self, url: str, key: str, value: Any) -> None:
        """
        Record something about an action item in its metadata, where rules
        can see it as meta/<key>. Call save_metadata() to keep it.

        :param key:
            What to call it: a name usable in expressions.
        :param value:
            Any JSON-compatible value, or None to remove the annotation.
        """
        if not key.isidentifier():
            raise ValueError(f"Not a valid name for an annotation: {key}")
        if key in _MANAGED_METADATA:
            raise ValueError(f"Not an annotation, but managed by monoqueue: {key}")
        url = self.resolve(url)
        if value is None:
            self.metadata(url).pop(key, None)
        else:
            self.metadata(url)[key] = value
        self.mark_dirty(url)
        if url in self.items:
            self._score_item(url)

    def link(self, url: str, target: str) -> str:
        """
        Link an action item into another one, e.g. a browser tab into the
        GitHub issue promoted from it: from then on, they are one item,
        at the target's URL, combining both items' data, and listing the
        linked URLs in its links metadata.

        :return:
            The target's normalized URL.
        """
        url, target = self.normalize(url), self.normalize(target)
        # Link to the end of any chain of links, so that items never move twice.
        while self.metadata(target).get("linked_to"):
            target = self.metadata(target)["linked_to"]
        if url == target:
            raise ValueError(f"Cannot link an item to itself: {url}")
        source, dest = self.metadata(url), self.metadata(target)
        source["linked_to"] = target
        links = dest.setdefault("links", [])
        for linked in [url] + source.pop("links", []):
            if linked not in links:
                links.append(linked)
            self.metadata(linked)["linked_to"] = target
            self.mark_dirty(linked)
        # The target inherits what the item had, unless it has its own.
        for key, value in source.items():
            if key != "linked_to":
                dest.setdefault(key, value)
        self.mark_dirty(target)
        self._apply_links()
        self._impact.pop(url, None)
        if target in self.items:
            self._score_item(target)
        return target

    def unlink(self, url: str) -> str:
        """
        Undo a link, so that the linked item is an item of its own again,
        as saved by the last update. What the target inherited from it is
        removed from the target, unless changed since.

        :param url:
            The URL that was linked into another, not that other one.
        :return:
            The URL of the item it was linked into.
        """
        url = self.normalize(url)
        source = self._metadata.get(url, {})
        if not source.get("linked_to"):
            raise ValueError(f"Not linked into another item: {url}")
        target = source.pop("linked_to")
        dest = self.metadata(target)
        dest["links"] = [link for link in dest.get("links", []) if link != url]
        if not dest["links"]:
            del dest["links"]
        for key, value in source.items():
            if key in dest and dest[key] == value:
                del dest[key]
        self.mark_dirty(url)
        self.mark_dirty(target)

        # The items in memory are merged already, but those on disk are not.
        self.items = self._load(self.items_path)
        self._apply_links()
        self._score()
        return target

    def _apply_links(self) -> None:
        """
        Merge each linked item into the item it is linked to.
        """
        for url in [
            u for u in self.items if self._metadata.get(u, {}).get("linked_to")
        ]:
            target = self._metadata[url]["linked_to"]
            data = self.items.pop(url)
            # Note: This is about the linked URL, not the target: e.g. a public
            # issue linked into a private task must not make the task public.
            data.pop("public", None)
            if target not in self.items:
                # E.g. a new issue its source has not fetched yet.
                self.items[target] = data
                continue
            merged = self.items[target]
            sources = merged.get("sources", []) + [
                s for s in data.get("sources", []) if s not in merged.get("sources", [])
            ]
            merge_item(
                merged,
                {
                    k: v
                    for k, v in data.items()
                    if k not in merged or k in ("created", "updated")
                },
            )
            if sources:
                merged["sources"] = sources

    def defer(self, url: str, until: datetime.datetime) -> None:
        """
        Defer the given action item for a specified amount of time.
        :param url:
            The URL of the action item to defer.
        :param until:
            datetime.datetime object indicating deferral time.
        """
        metadata = self.metadata(url)
        metadata["deferred_at"] = time.string(time.now())
        metadata["deferred_until"] = time.string(until)
        self.mark_dirty(url)

    def active(self, url: str) -> bool:
        """
        Get whether the given URL's action item is currently active.
        If it was previously deferred until later, and the deferral
        time has not yet come to pass, then the URL will be inactive.
        :param url:
            The action item URL to check if active.
        :return:
            True if the action item is currently active, False if not.
        """
        if url not in self.items:
            return False
        metadata = self.metadata(url)
        if metadata is None or "deferred_until" not in metadata:
            return True

        item = self.item(url)
        if "deferred_at" in metadata and "updated" in item:
            # Check whether item has changed since deferral occurred.
            deferred_at = time.str2dt(metadata["deferred_at"])
            updated = time.str2dt(item["updated"])
            if updated > deferred_at:
                return True

        # Check whether the deferral time has already passed.
        deferred_until = time.str2dt(metadata["deferred_until"])
        return time.now() >= deferred_until

    def impact(self, url: str) -> ImpactScore:
        """
        Get impact score for the given URL.
        :param url:
            The action item URL for which to obtain the impact score.
        :return:
            The impact score.
        """
        return self._impact.get(url)

    @staticmethod
    def _load(path: Path) -> dict[str, Any]:
        log.debug("Loading %s...", path)

        if not path.exists():
            log.debug("No existing items at %s", path)
            return {}
        with open(path) as f:
            return json.load(f)

    def _score(self):
        log.debug("Scoring action items...")

        # Initially, each rule has not applied to any action items.
        unused_rules = {consequence for _, consequence in self.rules}

        self._impact.clear()
        for url in self.items:
            self._score_item(url, unused_rules)

        # Warn about rules that never applied to an action item.
        for _, consequence in self.rules:
            if consequence in unused_rules:
                log.debug("Irrelevant rule: %s", consequence)

    def _score_item(self, url: str, unused_rules: set | None = None) -> None:
        item = self.items[url]

        # Compute time-sensitive age fields.
        if "created" in item:
            created_age = time.age(item["created"])
            item["seconds_since_creation"] = created_age.total_seconds()
        if "updated" in item:
            updated_age = time.age(item["updated"])
            item["seconds_since_update"] = updated_age.total_seconds()
        if item.get("due"):
            item["seconds_until_due"] = -time.age(item["due"]).total_seconds()
        if item.get("start"):
            item["seconds_until_start"] = -time.age(item["start"]).total_seconds()
        accessed = [
            t["last_accessed"] for t in item.get("tabs", []) if t.get("last_accessed")
        ]
        if accessed:
            tab_age = time.age(max(accessed, key=time.str2dt))
            item["seconds_since_tab_access"] = tab_age.total_seconds()

        info = self._info(url)
        score_value = 1
        score_rules = []
        for expression, consequence in self.rules:
            # Try to apply the rule to this action item.
            applies = evaluate(expression, info)
            if not applies:
                continue  # Rule does not apply.

            # The rule applies. Mark it as used.
            if unused_rules is not None:
                unused_rules.discard(consequence)

            # Consequences are of the form:
            #
            #   +3: next-release milestone
            #   ^^  ^
            #   ||  \-- description
            #   |\----- score modification value
            #   \------ operator (+, -, x, or /)
            #
            # So in the above example, the score should increase by 3.
            #
            # If the score modification value is X instead of a number,
            # it is expected the rule application will return the number.
            # For example:
            #
            #   issue/comments -> +X: number of comments
            #
            # The above rule should increase the score by the comment count.

            op = consequence[0]
            smv = consequence[1 : consequence.index(":")]

            if smv == "X":
                # Score mod value is the rule evaluation result.
                smv = float(applies)
                # Replace X with the actual number, legibly rounded.
                shown = f"{smv:.1f}".removesuffix(".0")
                consequence = f"{op}{shown}{consequence[2:]}"
            else:
                # Score mod value is a constant declared in the consequence.
                smv = float(smv)

            # Now change the score using the operator and score modification value.
            if op == "+":
                score_value += smv
            elif op == "-":
                score_value = max(1, score_value - smv)
            elif op == "x":
                score_value *= smv
            elif op == "/":
                score_value = max(1, score_value / smv)
            else:
                raise RuntimeError(f"Invalid rule consequence: {consequence}")

            # Record the consequence on this item's list of applied rules.
            score_rules.append(consequence)

        self._impact[url] = ImpactScore(score_value, score_rules)
