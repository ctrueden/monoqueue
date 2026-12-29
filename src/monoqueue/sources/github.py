#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# sources/github.py
# ------------------------------------------------------------------------

"""
Routines to download and organize information from GitHub.
"""

import datetime
import json
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from ..log import log

_SEARCH_BASE = "https://api.github.com/search/issues"
_DELAY = 7
_MAX_PAGES = 200

DEFAULT_CACHE_DIR = Path("~/.cache/monoqueue/github").expanduser()
DEFAULT_MAX_AGE = 14400  # 4 hours


def update(mq, config):
    orgs, users = _owners(config)
    progress = None
    if mq.progress:

        def progress(fetched, total):
            mq.progress(True)

    token = config.get("token") or gh_token()
    items = fetch_items(orgs=orgs, users=users, token=token, progress=progress)
    if mq.progress:
        mq.progress(None)
    public = public_repos(orgs | users, token)
    for issue in items:
        data = {
            "title": issue["title"],
            "created": issue["created_at"],
            "updated": issue["updated_at"],
            "issue": issue,
        }
        if _repo_slug(issue).lower() in public:
            data["public"] = True
        mq.put(issue["html_url"], data)


def public_repos(
    owners, token=None, cache_dir=DEFAULT_CACHE_DIR, max_age=DEFAULT_MAX_AGE
):
    """
    Get the names (owner/repo, in lower case) of the owners' public repositories.

    Issues do not tell whether their repository is public. We ask for those
    that are, not for those that are private, so that whatever goes wrong,
    nothing private passes for public.
    """
    owners = sorted(owners)
    cache = Path(cache_dir) / "public.json"
    try:
        cached = json.loads(cache.read_text())
        if cached["owners"] == owners and time.time() - cached["fetched"] < max_age:
            return set(cached["repos"])
    except (OSError, ValueError, KeyError):
        pass  # Missing or damaged.

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            lists = list(pool.map(lambda o: _owner_public_repos(o, token), owners))
    except requests.RequestException as e:
        log.warning("Cannot tell which repositories are public: %s", e)
        return set()
    repos = {repo for found in lists for repo in found}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(
        json.dumps({"owners": owners, "fetched": time.time(), "repos": sorted(repos)})
    )
    return repos


def _owner_public_repos(owner, token):
    headers = {"User-Agent": "monoqueue"}
    if token:
        headers["Authorization"] = f"token {token}"
    url = f"https://api.github.com/users/{owner}/repos?per_page=100"
    repos = []
    while url:
        resp = requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        repos.extend(
            repo["full_name"].lower()
            for repo in resp.json()
            if repo.get("visibility") == "public"
        )
        url = resp.links.get("next", {}).get("url")
    return repos


def _repo_slug(issue):
    return issue["repository_url"].removeprefix("https://api.github.com/repos/")


def gh_token():
    """
    Get the GitHub token of the gh command line tool, if it is logged in.
    This avoids needing a separate token in the monoqueue configuration.
    """
    if not shutil.which("gh"):
        return None
    result = subprocess.run(
        ["gh", "auth", "token"], capture_output=True, text=True, check=False
    )
    token = result.stdout.strip()
    return token if result.returncode == 0 and token else None


def fetch_items(
    orgs=(),
    users=(),
    token=None,
    cache_dir=DEFAULT_CACHE_DIR,
    max_age=DEFAULT_MAX_AGE,
    refresh=False,
    progress=None,
):
    """Fetch open GitHub issues/PRs for the given orgs and users.

    Results are cached to disk under cache_dir/<owner>/ as per-repo JSON
    files and refreshed incrementally once the cache is older than max_age
    seconds. Pass refresh=True to discard the cache and re-fetch everything.
    """
    cache_dir = Path(cache_dir)
    orgs, users = set(orgs), set(users)
    if not orgs and not users:
        return []

    # Record before the first HTTP request so the next incremental window
    # doesn't miss items updated while this fetch is in progress.
    fetch_start = _utcnow()

    if not refresh:
        cached_items, oldest = _load_cache(cache_dir, orgs, users)
        if oldest is not None:
            age = (_parse_ts(fetch_start) - _parse_ts(oldest)).total_seconds()
            if age <= max_age:
                items = list(cached_items.values())
                if progress:
                    progress(len(items), len(items))
                return items
            since = oldest
        else:
            cached_items, since = {}, None
    else:
        cached_items, since = {}, None

    ghi = GitHubIssues(token=token, progress=progress)
    ghi.download(_build_query(orgs, users, since))

    for item in ghi.issues:
        item_id = str(item["id"])
        if item.get("state") == "open":
            cached_items[item_id] = item
        else:
            cached_items.pop(item_id, None)

    _write_cache(cache_dir, orgs, users, cached_items, fetch_start)
    return list(cached_items.values())


def _owners(config):
    """
    Get the sets of configured orgs and users.

    Note: Arbitrary search queries are not supported, because refreshing the
    cache needs a query of its own: one that also matches closed issues, so
    that they can be dropped. An issue that merely stopped matching some other
    search term (e.g. a label) would never be noticed, and stay forever.
    """
    if "query" in config:
        raise ValueError(
            "The query option is no longer supported; list the GitHub "
            "organizations and users in the orgs and users options instead"
        )
    orgs, users = (
        {name.strip() for name in config.get(key, "").split(",") if name.strip()}
        for key in ("orgs", "users")
    )
    if not orgs and not users:
        raise ValueError("No GitHub orgs or users configured")
    return orgs, users


def _build_query(orgs, users, since=None):
    parts = sorted(f"org:{o}" for o in orgs) + sorted(f"user:{u}" for u in users)
    parts.append(f"updated:>{since}" if since else "is:open")
    return "+".join(parts)


def _utcnow():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(ts):
    return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _load_cache(cache_dir, orgs, users):
    """Return (items_dict, oldest_fetched_at) for the given owners.

    oldest_fetched_at is None if any owner has no _meta.json, signalling
    that a full fetch is needed.
    """
    items, oldest = {}, None
    for owner in sorted(orgs | users):
        meta_file = cache_dir / owner / "_meta.json"
        if not meta_file.exists():
            return {}, None
        meta = json.loads(meta_file.read_text())
        ts = meta.get("fetched_at")
        if not ts:
            return {}, None
        if oldest is None or ts < oldest:
            oldest = ts
        for repo_file in sorted((cache_dir / owner).glob("*.json")):
            if repo_file.name != "_meta.json":
                items.update(json.loads(repo_file.read_text()).get("items", {}))
    return items, oldest


def _write_cache(cache_dir, orgs, users, all_items, fetched_at):
    """Write per-repo JSON files and per-owner _meta.json files."""
    repo_items: dict[tuple[str, str], dict] = {}
    for item_id, item in all_items.items():
        owner, _, repo = _repo_slug(item).partition("/")
        repo_items.setdefault((owner, repo), {})[item_id] = item

    for owner in orgs | users:
        d = cache_dir / owner
        d.mkdir(parents=True, exist_ok=True)

        # Include repos that previously had files so newly-empty ones get
        # overwritten with {} rather than left with stale data.
        repos = {f.stem for f in d.glob("*.json") if f.name != "_meta.json"}
        repos |= {repo for (o, repo) in repo_items if o == owner}

        for repo in repos:
            (d / f"{repo}.json").write_text(
                json.dumps(
                    {
                        "fetched_at": fetched_at,
                        "items": repo_items.get((owner, repo), {}),
                    },
                    indent=2,
                )
            )
        (d / "_meta.json").write_text(json.dumps({"fetched_at": fetched_at}, indent=2))


class GitHubIssues:
    def __init__(self, items=None, token=None, progress=None):
        self._token = token
        self.issues = [] if items is None else items
        self._progress = progress

    def load(self, filepath):
        """Load issues from the given JSON file."""
        with open(filepath) as f:
            self.issues.extend(json.loads(f.read()))

    def save(self, filepath):
        """Save issues to the given JSON file."""
        with open(filepath, "w") as f:
            json.dump(self.issues, f, sort_keys=True, indent=4)

    def download(self, query):
        """Download issues from GitHub according to the given query."""
        url = self._search_url(query)
        for _ in range(_MAX_PAGES):
            url, total = self._download_page(url, query)
            if self._progress:
                self._progress(len(self.issues), total)
            if not url:
                break
            time.sleep(_DELAY)

    def _download_page(self, url, query):
        headers = {"User-Agent": "monoqueue"}
        if self._token:
            headers["Authorization"] = f"token {self._token}"
        log.debug("Downloading %s", url)
        resp = requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        self.issues.extend(data["items"])
        total = data.get("total_count", len(self.issues))
        next_url = resp.links.get("next", {}).get("url")
        if not next_url and total > 1000 and data["items"]:
            # Work around GitHub's 1000-result search cap.
            next_url = self._search_url(
                f"{query}+created:>{data['items'][-1]['created_at']}"
            )
        return next_url, total

    @staticmethod
    def _search_url(query):
        return f"{_SEARCH_BASE}?q={query}&sort=created&order=asc&per_page=100"
