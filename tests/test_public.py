#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# test_public.py
# ------------------------------------------------------------------------

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from monoqueue.log import log
from monoqueue.sources import discourse, github


def _response(data, next_url=None):
    response = mock.Mock(links={"next": {"url": next_url}} if next_url else {})
    response.json.return_value = data
    return response


class TestPublic(unittest.TestCase):
    """
    Tests that only what is known to be public is said to be.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _repos(self, get, owners=("Me",), max_age=60):
        with mock.patch.object(github.requests, "get", side_effect=get) as mocked:
            repos = github.public_repos(set(owners), "t", self._tmp.name, max_age)
        return repos, mocked.call_count

    def test_repos(self):
        def get(url, **_):
            if "page=2" in url:
                return _response([{"full_name": "Me/Two", "visibility": "public"}])
            return _response(
                [
                    {"full_name": "Me/One", "visibility": "public"},
                    {"full_name": "Me/Secret", "visibility": "private"},
                    {"full_name": "Me/Internal", "visibility": "internal"},
                    {"full_name": "Me/Unknown"},
                ],
                "https://api.github.com/users/Me/repos?page=2",
            )

        expected = {"me/one", "me/two"}
        self.assertEqual((expected, 2), self._repos(get))
        self.assertEqual((expected, 0), self._repos(get))
        self.assertEqual((expected, 2), self._repos(get, max_age=0))
        self.assertEqual((expected, 4), self._repos(get, owners=("Me", "You")))

    def test_repos_unknown(self):
        def fail(url, **_):
            raise requests.ConnectionError("down")

        with self.assertLogs(log, "WARNING"):
            self.assertEqual((set(), 1), self._repos(fail))
        self.assertFalse((Path(self._tmp.name) / "public.json").exists())

    def test_github_items(self):
        def issue(repo):
            return {
                "html_url": f"https://github.com/{repo}/issues/1",
                "repository_url": f"https://api.github.com/repos/{repo}",
                "title": "T",
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            }

        mq = mock.Mock(progress=None)
        with (
            mock.patch.object(
                github, "fetch_items", return_value=[issue("Me/One"), issue("Me/Two")]
            ),
            mock.patch.object(github, "public_repos", return_value={"me/one"}),
        ):
            github.update(mq, {"query": "user:Me", "token": "t"})
        one, two = (call.args[1] for call in mq.put.call_args_list)
        self.assertIs(True, one["public"])
        self.assertNotIn("public", two)

    def test_categories(self):
        search = discourse.DiscourseSearch("https://forum.example.com")

        def is_public(data, category=5):
            with mock.patch.object(
                discourse.requests, "get", return_value=_response(data)
            ):
                return search.is_public(category)

        self.assertIs(True, is_public({"category": {"read_restricted": False}}))
        self.assertIs(False, is_public({"category": {"read_restricted": True}}))
        self.assertIs(False, is_public({}, category=None))
        with self.assertLogs(log, "WARNING"):
            self.assertIsNone(is_public({"category": {}}))


if __name__ == "__main__":
    unittest.main()
