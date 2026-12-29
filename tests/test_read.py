#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# test_read.py
# ------------------------------------------------------------------------

import contextlib
import io
import unittest
from unittest import mock

import requests

from monoqueue import Monoqueue, cli
from monoqueue.config import Config
from monoqueue.log import log
from monoqueue.sources import discourse

FORUM = {"handler": "discourse", "username": "me", "key": "secret"}
SOURCES = {"github": {"query": "user:me"}, "forum.example.com": FORUM}


class TestRead(unittest.TestCase):
    def _read(self, url, pages=(), status=200):
        """
        Run mq read, with the forum giving the pages, then empty ones.
        """

        def get(url, params, **_):
            response = requests.Response()
            response.status_code = status
            page = params["page"]
            response._content = (pages[page - 1] if page <= len(pages) else "").encode()
            return response

        out = io.StringIO()
        mq = Monoqueue(Config(sources=SOURCES))
        with (
            mock.patch.object(cli, "Monoqueue", return_value=mq),
            mock.patch.object(discourse.requests, "get", side_effect=get) as self.get,
            contextlib.redirect_stdout(out),
        ):
            code = cli.COMMANDS["read"].run([url])
        return code, out.getvalue()

    def test_topic(self):
        for path in ("t/12", "t/12/7", "t/a-title/12", "t/3d-title/12/7?u=me"):
            with self.subTest(path=path):
                code, out = self._read(
                    f"https://forum.example.com/{path}", ["One é\n", "Two\n"]
                )
                self.assertEqual((0, "One é\n\nTwo\n\n"), (code, out))
                for page, call in enumerate(self.get.call_args_list, 1):
                    self.assertEqual("https://forum.example.com/raw/12", call.args[0])
                    self.assertEqual({"page": page}, call.kwargs["params"])
                    self.assertEqual("secret", call.kwargs["headers"]["Api-Key"])
                    self.assertFalse(call.kwargs["allow_redirects"])

    def test_not_a_topic(self):
        for url in (
            "https://github.com/me/repo/issues/1",
            "https://forum.example.com/u/me",
            "https://forum.example.com.evil.org/t/12",
            "https://evil.org/https://forum.example.com/t/12",
            "http://forum.example.com/t/12",
        ):
            with self.subTest(url=url), self.assertLogs(log, "ERROR"):
                self.assertEqual((2, ""), self._read(url))
                self.get.assert_not_called()

    def test_failure(self):
        for status in (302, 403, 404):
            with self.subTest(status=status), self.assertLogs(log, "ERROR") as logs:
                code, out = self._read(
                    "https://forum.example.com/t/12", ["No"], status=status
                )
                self.assertEqual((1, ""), (code, out))
                self.assertNotIn("secret", "".join(logs.output))


if __name__ == "__main__":
    unittest.main()
