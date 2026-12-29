#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# test_github.py
# ------------------------------------------------------------------------

import unittest

from monoqueue.sources.github import _build_query, _owners


class TestGitHub(unittest.TestCase):
    def test_owners(self):
        orgs, users = _owners({"orgs": "b, a,", "users": "me"})
        self.assertEqual(({"a", "b"}, {"me"}), (orgs, users))
        self.assertEqual("org:a+org:b+user:me+is:open", _build_query(orgs, users))
        self.assertEqual(
            "org:a+org:b+user:me+updated:>2026-01-01T00:00:00Z",
            _build_query(orgs, users, "2026-01-01T00:00:00Z"),
        )
        self.assertEqual((set(), {"me"}), _owners({"users": "me"}))

    def test_invalid_owners(self):
        for config in ({}, {"orgs": " , "}, {"query": "org:a", "orgs": "a"}):
            with self.assertRaises(ValueError):
                _owners(config)


if __name__ == "__main__":
    unittest.main()
