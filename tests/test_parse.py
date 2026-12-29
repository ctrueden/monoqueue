#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# test_parse.py
# ------------------------------------------------------------------------

import unittest
from typing import ClassVar

from monoqueue import parse


class TestParse(unittest.TestCase):
    data: ClassVar[dict] = {
        "greetings": {"aloha", "hello", "salutations", "felicitations"},
        "farewells": {"goodbye", "ciao", "see ya", "aloha"},
        "people": [
            {"name": "Goofus", "age": 13},
            {"name": "Gallant", "age": 14},
        ],
        "outer": {"inner": {"innermost": 44}},
    }

    # def test_any(self):
    #     self.assertTrue(parse.evaluate("any(greeting in farewells for greeting in greetings)", self.data))
    #     self.assertTrue(parse.evaluate("any(name == 'Gallant' for name in people/name)", self.data))
    #     self.assertFalse(parse.evaluate("any(name == 'Chuckles' for name in people/name)", self.data))

    # def test_all(self):
    #     self.assertTrue(parse.evaluate("all(age < 15 for age in people/age)", self.data))
    #     self.assertFalse(parse.evaluate("all(age > 13 for age in people/age)", self.data))

    def test_binary_op(self):
        self.assertEqual(
            ["Goofus", "Gallant", 13, 14],
            parse.evaluate("people/name + people/age", self.data),
        )
        self.assertEqual(
            {"goodbye", "ciao", "see ya"},
            parse.evaluate("farewells - greetings", self.data),
        )
        self.assertEqual({"aloha"}, parse.evaluate("greetings & farewells", self.data))

    def test_inclusion(self):
        self.assertTrue(parse.evaluate("'Gallant' in people/name", self.data))
        self.assertFalse(parse.evaluate("'Gallant' in people/age", self.data))

    def test_boolean_ops(self):
        self.assertTrue(parse.evaluate("True or False", self.data))
        self.assertFalse(parse.evaluate("True and False", self.data))
        self.assertTrue(parse.evaluate("False or True or False", self.data))
        self.assertFalse(parse.evaluate("True and True and False", self.data))

        # True or (False and False) -> True or False
        self.assertTrue(parse.evaluate("True or False and False", self.data))

        # (True and False) or False -> False or False
        self.assertFalse(parse.evaluate("True and False or False", self.data))

    def test_chained_comparison(self):
        self.assertTrue(parse.evaluate("0 <= outer/inner/innermost < 50", self.data))
        self.assertFalse(parse.evaluate("0 <= outer/inner/innermost < 40", self.data))
        self.assertFalse(parse.evaluate("50 < outer/inner/innermost < 60", self.data))
        # Missing data never satisfies an ordering.
        self.assertFalse(parse.evaluate("0 <= nothing < 40", self.data))

    def test_slash_access(self):
        self.assertEqual(44, parse.evaluate("outer/inner/innermost", self.data))
        self.assertEqual(
            ["Goofus", "Gallant"], parse.evaluate("people/name", self.data)
        )

    def _check(self, cases, data=None):
        for expr, expected in cases.items():
            with self.subTest(expr=expr):
                value = parse.evaluate(expr, self.data if data is None else data)
                self.assertEqual(expected, value)
                self.assertIs(type(expected), type(value))

    def test_missing_data(self):
        self._check(
            {
                "nothing": None,
                "nothing/more/names": None,
                "outer/nothing/more": None,
                "nothing + 1": None,
                "1 / nothing": None,
                "nothing < 1": False,
                "nothing >= 1": False,
                "nothing == 1": False,
                "nothing != 1": True,
                "nothing is None": True,
                "1 in nothing": False,
                "1 not in nothing": True,
                "not nothing": True,
                "nothing or 5": 5,
                "nothing and 5": None,
            }
        )

    def test_slash_digs_or_divides(self):
        data = {"n": 10, "two": 2, "s": "text", "d": {"two": "dug"}, "l": [{}, None]}
        self._check(
            {
                "n / two": 5.0,
                "n / 4": 2.5,
                "d/two": "dug",
                "l/two": [None, None],
                "(n / two) / two": 2.5,
            },
            data,
        )
        # Text has no fields, nor can it be divided.
        self.assertIsNone(parse.evaluate("s/nothing", data))
        with self.assertRaises(TypeError):
            parse.evaluate("s/two", data)

    def test_literals(self):
        self._check(
            {
                '44 in (outer/inner/innermost, "x")': True,
                '"x" not in ["y"]': True,
                "(1, 2) == (1, 2)": True,
                "{1, 1}": {1},
                '{"a": 1}/a': 1,
                "-outer/inner/innermost if False else 3": 3,
            }
        )

    def test_boolean_values_and_short_circuit(self):
        self._check(
            {
                "0 or 7 or 1 / 0": 7,
                "1 and 0 and 1 / 0": 0,
                "1 and 2": 2,
                "0 or None": None,
                "1 > 2 > 1 / 0": False,
                "1 if True else 1 / 0": 1,
            }
        )

    def test_unsupported(self):
        for expr in ("len(people)", "people[0]", "[p for p in people]", "{**outer}"):
            with self.subTest(expr=expr), self.assertRaises(TypeError):
                parse.evaluate(expr, self.data)
        with self.assertRaises(SyntaxError):
            parse.evaluate("1 +", self.data)


if __name__ == "__main__":
    unittest.main()
