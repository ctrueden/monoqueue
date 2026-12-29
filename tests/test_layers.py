#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# test_layers.py
# ------------------------------------------------------------------------

"""
Tests that monoqueue's layers import only the layers they may.
"""

import ast
import unittest
from pathlib import Path

import monoqueue

ROOT = Path(monoqueue.__file__).parent

# Everything not listed here is the core.
LAYERS = ("sources", "agent", "cli", "tui", "__main__")

# NB: Sources and the agent plugin are reached only via entry points.
ALLOWED = {
    "core": set(),
    "sources": {"core"},
    "agent": {"core"},
    "tui": {"core"},
    "cli": {"core", "tui"},
    "__main__": {"cli"},
}


def layer(module: str) -> str:
    """
    Get the layer of a module, given its dotted name within monoqueue.
    """
    first = module.split(".")[0]
    return first if first in LAYERS else "core"


def imports(path: Path):
    """
    Get the dotted names, within monoqueue, of all a file's imports from
    monoqueue, including those within functions.
    """
    package = path.relative_to(ROOT).parent.parts
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "monoqueue":
                    yield alias.name.partition(".")[2]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - node.level + 1]
            elif (node.module or "").split(".")[0] == "monoqueue":
                base = ()
            else:
                continue
            module = node.module or ""
            if not node.level:
                module = module.partition(".")[2]
            for alias in node.names:
                yield ".".join([*base, *filter(None, [module]), alias.name])


class TestLayers(unittest.TestCase):
    def test_imports(self):
        seen = set()
        for path in ROOT.rglob("*.py"):
            name = ".".join(path.relative_to(ROOT).with_suffix("").parts)
            source = layer(name)
            seen.add(source)
            for target in imports(path):
                with self.subTest(module=name, imports=target):
                    self.assertIn(layer(target), ALLOWED[source] | {source})
        self.assertEqual({"core", *LAYERS}, seen)


if __name__ == "__main__":
    unittest.main()
