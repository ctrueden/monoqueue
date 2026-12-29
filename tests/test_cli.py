#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# test_cli.py
# ------------------------------------------------------------------------

import contextlib
import datetime
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from monoqueue import Monoqueue, cli, time
from monoqueue.config import Config
from monoqueue.log import log

A = "https://example.com/a"
B = "https://example.com/b"
C = "https://example.com/c"

RULES = {"g": {"n": "n -> +X: n", "small": 'meta/triage/size == "S" -> +10: quick win'}}


class TestCLI(unittest.TestCase):
    """
    Tests the commands that scripts and agents use, on a queue on disk.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        mq = self._mq()
        old = "2026-01-01T00:00:00Z"
        mq.put(A, {"title": "A", "n": 1, "updated": old, "sources": ["tabs"]})
        mq.put(B, {"title": "B", "n": 2, "updated": old})
        mq.put(C, {"title": None, "n": 3, "updated": old})
        mq.save_items()

    def _mq(self):
        return Monoqueue(Config(rules=RULES), Path(self._tmp.name))

    def _run(self, command, *args, stdin=""):
        out = io.StringIO()
        with (
            mock.patch.object(cli, "Monoqueue", side_effect=self._mq),
            mock.patch("sys.stdin", io.StringIO(stdin)),
            contextlib.redirect_stdout(out),
        ):
            code = cli.COMMANDS[command].run(list(args))
        return code, out.getvalue()

    def _ls(self, *args):
        code, out = self._run("ls", "--json", *args)
        self.assertEqual(0, code)
        return json.loads(out)

    def _urls(self, *args):
        return [record["url"] for record in self._ls(*args)]

    def test_ls_json(self):
        records = self._ls()
        self.assertEqual([C, B, A], [r["url"] for r in records])
        self.assertEqual(
            {
                "rank": 3,
                "url": A,
                "title": "A",
                "link": A,
                "score": 2,
                "active": True,
                "sources": ["tabs"],
                "created": None,
                "updated": "2026-01-01T00:00:00Z",
                "due": None,
                "public": None,
                "meta": {},
            },
            records[2],
        )
        self.assertEqual([], self._ls("no such item"))

    def test_ls_where_and_limit(self):
        self.assertEqual([C, B], self._urls("--where", "n > 1"))
        self.assertEqual([C], self._urls("--where", "n > 1", "--limit", "1"))
        self.assertEqual([], self._urls("--limit", "0"))
        self.assertEqual([], self._urls("--where", "nonesuch/thing > 1"))
        self.assertEqual([B], self._urls("--where", "n > 1", "/b"))

    def test_ls_bad_where(self):
        for expr in ("n >", 'n > "x"', "f(n)", "n / 0"):
            with self.subTest(expr=expr), self.assertLogs(log, "ERROR"):
                self.assertEqual(2, self._run("ls", "--where", expr)[0])

    def test_annotate(self):
        triage = json.dumps({"size": "S", "actor": "agent"})
        self.assertEqual(0, self._run("annotate", A, "triage", triage)[0])
        self.assertEqual([A], self._urls("--where", 'meta/triage/actor == "agent"'))
        self.assertEqual([C, B], self._urls("--where", "not meta/triage"))
        self.assertEqual([A, C, B], self._urls())  # A rule applies to it now.

        self.assertEqual(0, self._run("annotate", A, "note", "-", stdin='"Hi"')[0])
        self.assertEqual("Hi", self._mq_loaded().metadata(A)["note"])

        self.assertEqual(0, self._run("annotate", A, "triage", "null")[0])
        self.assertEqual({"note": "Hi"}, self._mq_loaded().metadata(A))

    def _mq_loaded(self):
        mq = self._mq()
        mq.load()
        return mq

    def test_annotate_rejects(self):
        for code, args in (
            (1, ("https://example.com/unknown", "note", "1")),
            (2, (A, "note", "not JSON")),
            (2, (A, "deferred_until", '"2030-01-01"')),
            (2, (A, "not-a-name", "1")),
        ):
            with self.subTest(args=args), self.assertLogs(log, "ERROR"):
                self.assertEqual(code, self._run("annotate", *args)[0])
        self.assertFalse(self._mq().metadata_path.exists())

    def test_annotate_stamp(self):
        stale = '{"size": "S", "at": "2020-01-01T00:00:00Z"}'
        self.assertEqual(0, self._run("annotate", A, "t", "--stamp", stale)[0])
        value = self._mq_loaded().metadata(A)["t"]
        self.assertEqual("S", value["size"])
        self.assertLess(time.age(value["at"]).total_seconds(), 60)
        self.assertEqual([A], self._urls("--where", "meta/t/at > updated"))
        for bad in ("[1]", "null", '"text"'):
            with self.assertLogs(log, "ERROR"):
                self.assertEqual(2, self._run("annotate", A, "t", "--stamp", bad)[0])

    def test_public(self):
        mq = self._mq_loaded()
        mq.items[A]["public"] = True
        mq.items[B]["public"] = False
        mq.save_items()
        self.assertEqual([A], self._urls("--where", "public"))
        self.assertEqual(
            {A: True, B: False, C: None}, {r["url"]: r["public"] for r in self._ls()}
        )

        # A link must not make its target seem public, present or not.
        self._run("link", A, C)
        self.assertEqual([], self._urls("--where", "public"))
        self._run("unlink", A)
        self.assertEqual([A], self._urls("--where", "public"))
        self._run("link", A, "https://example.com/new")
        self.assertEqual([], self._urls("--where", "public"))

    def test_unlink(self):
        self._run("annotate", A, "note", '"From A"')
        self._run("annotate", B, "own", '"From B"')
        self._run("link", A, B)
        self._run("link", C, B)
        self.assertEqual([B], self._urls())

        code, out = self._run("unlink", A)
        self.assertEqual((0, f"{B}\n"), (code, out))
        self.assertEqual({A, B}, set(self._urls()))
        mq = self._mq_loaded()
        self.assertEqual({"note": "From A"}, mq.metadata(A))
        self.assertEqual({"own": "From B", "links": [C]}, mq.metadata(B))
        self.assertEqual("A", mq.title(A))
        self.assertEqual(1, mq.item(A)["n"])

        self._run("unlink", C)
        self.assertEqual({"own": "From B"}, self._mq_loaded().metadata(B))
        self.assertEqual([C, B, A], self._urls())

    def test_unlink_keeps_later_changes(self):
        self._run("annotate", A, "note", '"From A"')
        self._run("link", A, B)
        self._run("annotate", B, "note", '"Newer"')
        self._run("unlink", A)
        self.assertEqual({"note": "Newer"}, self._mq_loaded().metadata(B))

    def test_unlink_target(self):
        self._run("link", A, B)
        with self.assertLogs(log, "ERROR") as logs:
            self.assertEqual(1, self._run("unlink", B)[0])
        self.assertIn(A, logs.output[1])

    def test_link_back_is_refused(self):
        self._run("link", A, B)
        with self.assertLogs(log, "ERROR"):
            self.assertEqual(2, self._run("link", B, A)[0])
        self.assertEqual({"links": [A]}, self._mq_loaded().metadata(B))

    def test_annotate_linked_item(self):
        self._run("link", A, B)
        self._run("annotate", A, "note", '"Hi"')
        self.assertEqual("Hi", self._mq_loaded().metadata(B)["note"])

    def test_defer(self):
        self.assertEqual(0, self._run("defer", C, "3")[0])
        self.assertEqual([B, A], self._urls())
        (c,) = self._ls("--all", "/c")
        self.assertEqual((None, False), (c["rank"], c["active"]))
        self.assertIn("- [4.0]", self._run("ls", "--all")[1])

        self._run("defer", C, "0")
        self.assertEqual([C, B, A], self._urls())
        with self.assertLogs(log, "ERROR"):
            self.assertEqual(1, self._run("defer", "https://example.com/x", "3")[0])

    def test_defer_until_date(self):
        until = cli._until("2027-01-15")
        self.assertEqual(datetime.datetime(2027, 1, 15).astimezone(), until)
        with (
            self.assertRaises(SystemExit),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self._run("defer", A, "someday")

    def test_info(self):
        code, out = self._run("info", "--json", "/a")
        self.assertEqual(0, code)
        (record,) = json.loads(out)
        self.assertEqual(["+1: n"], record["rules"])
        self.assertEqual(1, record["item"]["n"])
        self.assertIn("(rank 3 of 3)", self._run("info", "/a")[1])

    def _info_urls(self, *args):
        code, out = self._run("info", "--json", *args)
        return code, [record["url"] for record in json.loads(out)]

    def test_info_matches_full_urls_exactly(self):
        mq = self._mq_loaded()
        mq.put(f"{A}bc", {"title": "ABC", "n": 0})
        mq.save_items()
        self.assertEqual((0, [A]), self._info_urls(A))
        self.assertEqual((0, [A]), self._info_urls(f"{A}#fragment"))
        self.assertEqual((0, [A, f"{A}bc"]), self._info_urls("example.com/a"))
        with self.assertLogs(log, "ERROR") as logs:
            self.assertEqual((1, [B]), self._info_urls(f"{A}b", B))
        self.assertIn(f"Not in the queue: {A}b", logs.output[0])

        self._run("link", A, B)
        self.assertEqual((0, [B]), self._info_urls(A))


if __name__ == "__main__":
    unittest.main()
