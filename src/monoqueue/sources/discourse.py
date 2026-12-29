#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# sources/discourse.py
# ------------------------------------------------------------------------

"""
Routines to download and organize information from Discourse.

https://docs.discourse.org/#tag/Search/operation/search

curl -X GET https://forum.image.sc/c/development/5.json \
 -H "Api-Key: <your-key-here>" \
 -H "Api-Username: ctrueden" | tee result

curl -i -sS -X GET -G https://forum.image.sc/search.json \
  --data-urlencode 'q=#development tags:imagej,imagej2,fiji,scijava,scifio status:open status:unsolved' \
  --data-urlencode 'page=2' \
  -H "Api-Key: <your-key-here>" \
  -H "Api-Username: ctrueden" | tee image-sc-forum-search-page-2.json
"""

import json
import re
import time

import requests

from ..log import log


def update(mq, config):
    baseurl = config.get("baseurl", f"https://{config['source']}")
    username = config["username"]
    key = config["key"]
    query = config["query"]

    search = DiscourseSearch(baseurl=baseurl, username=username, key=key)
    search._progress = mq.progress
    search.download(query)

    public = {
        category: search.is_public(category)
        for category in {topic.get("category_id") for topic in search.topics}
    }
    for topic in search.topics:
        mq.put(
            f"{baseurl}/t/{topic['id']}",
            {
                "title": topic["title"],
                "created": topic["created_at"],
                "updated": topic["last_posted_at"],
                "public": public[topic.get("category_id")],
                "topic": topic,
            },
        )


def read(url, config):
    """
    Get the text of a whole topic, given the URL of it or of one of its posts.
    """
    baseurl = config.get("baseurl", f"https://{config['source']}")
    match = re.match(
        re.escape(baseurl) + r"/t/(?:[^/?#]*[^/?#\d][^/?#]*/)?(\d+)\b", url
    )
    if not match:
        return None

    search = DiscourseSearch(baseurl, username=config["username"], key=config["key"])
    pages = []
    while True:
        # Note: Each page has up to 100 posts. The first one past the end is empty.
        page = search.raw(match.group(1), len(pages) + 1)
        if not page.strip():
            return "\n".join(pages)
        pages.append(page)


class DiscourseSearch:
    def __init__(self, baseurl, items=None, username=None, key=None):
        self._baseurl = baseurl
        self._username = username
        self._key = key
        self.topics = [] if items is None else items
        self._delay_per_request = 4
        self._max_requests = 100
        self._progress = None

    def load(self, filepath):
        """
        Load search data from the given JSON file.
        """
        with open(filepath) as f:
            result = json.loads(f.read())
            self.topics.update(result)

    def save(self, filepath):
        """
        Save search data to the given JSON file.
        """
        with open(filepath, "w") as f:
            return json.dump(self.topics, f, sort_keys=True, indent=4)

    def download(self, query: str):
        """
        Download content from Discourse according to the given query.
        """
        url = f"{self._baseurl}/search.json"

        # Note: Discourse API returns 400 when requesting page no > 10.
        page_limit = 10

        page = 1
        for _ in range(self._max_requests):
            more = self._download_page(url, query, page)
            if self._progress:
                self._progress(more)
            if page >= page_limit or not more:
                break
            page += 1
            time.sleep(self._delay_per_request)

    def is_public(self, category: int | None) -> bool | None:
        """
        Whether anyone can read the topics of a category, or None if unknown.
        Private messages have no category.
        """
        if category is None:
            return False
        try:
            response = requests.get(
                f"{self._baseurl}/c/{category}/show.json",
                headers=self._headers(),
                timeout=30,
            )
            response.raise_for_status()
            restricted = response.json()["category"]["read_restricted"]
        except (requests.RequestException, KeyError) as e:
            log.warning("Cannot tell whether category %s is public: %s", category, e)
            return None
        return restricted is False

    def raw(self, topic: str, page: int) -> str:
        """
        Get the source text of a page of a topic's posts, with their authors.
        """
        response = requests.get(
            f"{self._baseurl}/raw/{topic}",
            params={"page": page},
            headers=self._headers(),
            timeout=30,
            # Otherwise, the key would be sent along to wherever it leads.
            allow_redirects=False,
        )
        response.raise_for_status()
        if response.status_code != 200:
            raise requests.HTTPError(f"Unexpected response: {response.status_code}")
        response.encoding = "utf-8"
        return response.text

    def _headers(self) -> dict[str, str]:
        headers = {"User-Agent": "monoqueue"}
        if self._key:
            headers["Api-Key"] = f"{self._key}"
        if self._username:
            headers["Api-Username"] = f"{self._username}"
        return headers

    def _download_page(self, url: str, query: str, page: int):
        log.debug("Downloading %s page %d", url, page)
        params = {"q": query, "page": page}
        response = requests.get(url, params=params, headers=self._headers())
        response.raise_for_status()
        result = response.json()
        if "topics" in result:
            self.topics.extend(result["topics"])

        gsr = result.get("grouped_search_result", {})
        return gsr.get("more_full_page_results", False)
