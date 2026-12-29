#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# parse.py
# ------------------------------------------------------------------------

"""
A custom parser for rule expressions, to avoid using the eval command.

This little parser enables our own mini-DSL, which has a conveniently succinct
data-structure delving mechanism with the divide (/) operator. For example:

    issue/assignee/login in issue/assignees/login

Is False for the given action item data:

    {
        "issue": {
            "url": "https://github.com/myorg/myrepo/issue/1",
            "assignee": {
                "id": 123,
                "login": "capone",
                "url": "https://api.github.com/users/capone"
            },
            "assignees": [
                {
                    "id": 456,
                    "login": "bonnie",
                    "url": "https://api.github.com/users/bonnie"
                },
                {
                    "id": 789,
                    "login": "clyde",
                    "url": "https://api.github.com/users/clyde"
                },
            ]
        }
    }

Because the expression evaluation leads to:

    "capone" in ["bonnie", "clyde"]

Other unary and binary operators, as well as regular Python constants,
are available, but arbitrary function calls are notably *not* possible.

Missing data is None. Digging into it gives None, arithmetic involving it
gives None, and orderings involving it are false.

Each expression is compiled, once, into nested Python functions, since
walking its syntax tree for every action item would be many times slower.
"""

import ast
import operator
from collections.abc import Callable
from functools import cache
from typing import Any

Evaluator = Callable[[Any], Any]

_UNARY = {
    ast.Invert: operator.invert,
    ast.Not: operator.not_,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.MatMult: operator.matmul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.BitAnd: operator.and_,
    ast.FloorDiv: operator.floordiv,
}


def _ordering(op: Callable[[Any, Any], bool]) -> Callable[[Any, Any], bool]:
    return lambda a, b: False if a is None or b is None else op(a, b)


_COMPARE = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: _ordering(operator.lt),
    ast.LtE: _ordering(operator.le),
    ast.Gt: _ordering(operator.gt),
    ast.GtE: _ordering(operator.ge),
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
    ast.In: lambda a, b: False if b is None else a in b,
    ast.NotIn: lambda a, b: True if b is None else a not in b,
}


def evaluate(expr: str, data: Any) -> Any:
    """
    Evaluate an expression, with the given data as its variables.
    """
    return compiled(expr)(data)


@cache
def compiled(expr: str) -> Evaluator:
    """
    Compile an expression into a function that evaluates it on given data.

    :raise SyntaxError:
        If the expression is malformed.
    :raise TypeError:
        If the expression uses syntax that is not supported.
    """
    return _compile(expr, ast.parse(expr, mode="eval").body)


def _diggable(data: Any) -> bool:
    if isinstance(data, (str, bytes)):
        return False
    return hasattr(data, "get") or hasattr(data, "__iter__")


def _dig(data: Any, name: str) -> Any:
    """
    Get the named field of a dict, or of each element of a list.
    """
    if data is None:
        return None
    if hasattr(data, "get"):
        return data.get(name)
    if _diggable(data):
        return [_dig(element, name) for element in data]
    raise ValueError(f"Cannot get {name} of a {type(data).__name__}")


def _compile(expr: str, node: ast.AST) -> Evaluator:
    if isinstance(node, ast.Constant):
        value = node.value
        return lambda data: value

    if isinstance(node, ast.Name):
        name = node.id
        return lambda data: _dig(data, name)

    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        kind = {ast.Tuple: tuple, ast.List: list, ast.Set: set}[type(node)]
        elements = [_compile(expr, elt) for elt in node.elts]
        return lambda data: kind([element(data) for element in elements])

    if isinstance(node, ast.Dict) and None not in node.keys:
        entries = [
            (_compile(expr, k), _compile(expr, v))
            for k, v in zip(node.keys, node.values)
        ]
        return lambda data: {k(data): v(data) for k, v in entries}

    if isinstance(node, ast.IfExp):
        test, body, orelse = (
            _compile(expr, n) for n in (node.test, node.body, node.orelse)
        )
        return lambda data: body(data) if test(data) else orelse(data)

    if isinstance(node, ast.BoolOp):
        return _compile_bool(
            [_compile(expr, value) for value in node.values],
            stop_at=isinstance(node.op, ast.Or),
        )

    if isinstance(node, ast.UnaryOp):
        operand, unary = _compile(expr, node.operand), _UNARY[type(node.op)]
        return lambda data: unary(operand(data))

    if isinstance(node, ast.BinOp):
        left, right = _compile(expr, node.left), _compile(expr, node.right)
        binary = _BINARY[type(node.op)]
        if isinstance(node.op, ast.Div) and isinstance(node.right, ast.Name):
            return _compile_slash(left, right, node.right.id)
        return lambda data: _arithmetic(binary, left(data), right(data))

    if isinstance(node, ast.Compare):
        return _compile_compare(
            _compile(expr, node.left),
            [
                (_COMPARE[type(op)], _compile(expr, comparator))
                for op, comparator in zip(node.ops, node.comparators)
            ],
        )

    if isinstance(node, ast.Call):
        what = "function call"
    else:
        what = type(node).__name__
    raise TypeError(f"Unsupported {what}: {ast.get_source_segment(expr, node)}")


def _arithmetic(op: Callable[[Any, Any], Any], a: Any, b: Any) -> Any:
    return None if a is None or b is None else op(a, b)


def _compile_slash(left: Evaluator, right: Evaluator, name: str) -> Evaluator:
    """
    Compile left/name, which digs into the left side if it is a data
    structure, or else divides by the value of that name. E.g.
    issue/assignees means data["issue"]["assignees"].
    """

    def slash(data):
        value = left(data)
        if value is None:
            return None
        if _diggable(value):
            return _dig(value, name)
        return _arithmetic(operator.truediv, value, right(data))

    return slash


def _compile_bool(values: list[Evaluator], stop_at: bool) -> Evaluator:
    """
    Compile a series of ands or ors. As in Python, the result is the last
    value evaluated, and evaluation stops once the outcome is certain.
    """

    def boolean(data):
        result = None
        for value in values:
            result = value(data)
            if bool(result) is stop_at:
                break
        return result

    return boolean


def _compile_compare(
    left: Evaluator, rest: list[tuple[Callable[[Any, Any], bool], Evaluator]]
) -> Evaluator:
    """
    Compile a comparison, perhaps chained: a < b < c means a < b and b < c.
    """
    if len(rest) == 1:
        ((op, right),) = rest
        return lambda data: op(left(data), right(data))

    def chain(data):
        a = left(data)
        result = True
        for op, right in rest:
            b = right(data)
            result = op(a, b)
            if not result:
                break
            a = b
        return result

    return chain


def main():
    expr = input("Enter expression: ")
    result = evaluate(expr, data=None)
    print(result)


if __name__ == "__main__":
    main()
