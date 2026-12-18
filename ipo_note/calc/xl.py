"""Excel formulas for the calculation engine's metrics.

Every metric is defined once, in Python, by a small function of its inputs. This module reads that function's
syntax tree and writes the same arithmetic as an Excel formula template, with ``{0}``, ``{1}`` ... standing for the
inputs in order. The Working workbook fills the placeholders with cell references, so each calculated cell is a live
formula; the Excel parity test recalculates the workbook in Excel and compares every formula cell with the Python
value, so a wrong translation is caught, not trusted.

A function that cannot be translated faithfully (a search over whole lots, a rule object, a branch the workbook
cannot show) yields None: that metric is written as a value with its lineage instead of as a formula. Nothing is
ever translated by guess.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from decimal import Decimal
from functools import cache
from pathlib import Path


class _Unsupported(Exception):
    pass


@cache
def _tree(path: str) -> ast.Module | None:
    try:
        return ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return None


def _function_node(fn: Callable[..., object]) -> ast.Lambda | ast.FunctionDef | None:
    """The syntax tree of a lambda or a named function, found by file, line and parameter names."""
    code = getattr(fn, "__code__", None)
    if code is None:
        return None
    tree = _tree(code.co_filename)
    if tree is None:
        return None
    wanted = tuple(code.co_varnames[: code.co_argcount])
    if code.co_name != "<lambda>":
        named = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == code.co_name
                 and n.lineno == code.co_firstlineno and tuple(a.arg for a in n.args.args) == wanted]
        return named[0] if len(named) == 1 else None
    found = [n for n in ast.walk(tree) if isinstance(n, ast.Lambda) and n.lineno == code.co_firstlineno
             and tuple(a.arg for a in n.args.args) == wanted]
    if len(found) == 1:
        return found[0]
    first = next(iter(code.co_positions()), None)  # several lambdas on one line: the one holding the first instruction
    if first is None or first[0] is None:
        return None
    inside = [n for n in found if n.body.lineno <= first[0] <= (n.body.end_lineno or first[0])
              and (first[2] is None or n.body.col_offset <= first[2] <= (n.body.end_col_offset or first[2]))]
    return inside[0] if len(inside) == 1 else None


def _literal(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise _Unsupported(f"constant {value!r}")
    return format(Decimal(value), "f")


_BINARY = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Pow: "^"}
_COMPARE = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "=", ast.NotEq: "<>"}
_SAME_NAME = {"max": "MAX", "min": "MIN", "abs": "ABS"}
_MAX_ARGS = 200  # Excel stops at 255 arguments in one call


class _Translator:
    def __init__(self, fn: Callable[..., object], params: list[str], vararg: str | None, n_inputs: int):
        self.fn, self.vararg, self.n = fn, vararg, n_inputs
        self.params = {p: f"{{{i}}}" for i, p in enumerate(params)}
        self.free = dict(zip(fn.__code__.co_freevars, (c.cell_contents for c in (fn.__closure__ or ())), strict=False))  # type: ignore[attr-defined]

    def name(self, name: str) -> str:
        if name in self.params:
            return self.params[name]
        if name in self.free:
            return _literal(self.free[name])
        value = self.fn.__globals__.get(name)  # type: ignore[attr-defined]
        if isinstance(value, (int, Decimal)):
            return _literal(value)
        raise _Unsupported(f"name {name}")

    def expr(self, node: ast.expr) -> str:
        if isinstance(node, ast.Constant):
            return _literal(node.value)
        if isinstance(node, ast.Name):
            return self.name(node.id)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return f"({'-' if isinstance(node.op, ast.USub) else ''}{self.expr(node.operand)})"
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, ast.FloorDiv):
                return f"INT({self.expr(node.left)}/{self.expr(node.right)})"
            op = _BINARY.get(type(node.op))
            if op is None:
                raise _Unsupported(type(node.op).__name__)
            return f"({self.expr(node.left)}{op}{self.expr(node.right)})"
        if isinstance(node, ast.IfExp):
            return f"IF({self.test(node.test)},{self.expr(node.body)},{self.expr(node.orelse)})"
        if isinstance(node, ast.Call):
            return self.call(node)
        raise _Unsupported(type(node).__name__)

    def test(self, node: ast.expr) -> str:
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _COMPARE:
            return f"{self.expr(node.left)}{_COMPARE[type(node.ops[0])]}{self.expr(node.comparators[0])}"
        if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.Or, ast.And)):
            word = "OR" if isinstance(node.op, ast.Or) else "AND"
            return f"{word}({','.join(self.test(v) for v in node.values)})"
        raise _Unsupported("condition")

    def is_vararg(self, node: ast.expr) -> bool:
        return self.vararg is not None and isinstance(node, ast.Name) and node.id == self.vararg

    def fold(self, function: str) -> str:
        """Every input as the arguments of ``function``. A list longer than Excel allows in one call is grouped inside
        nested calls: SUM, MAX and MIN give the same result nested, MEDIAN does not and is left untranslated."""
        refs = [f"{{{i}}}" for i in range(self.n)]
        if not refs or (function == "MEDIAN" and len(refs) > _MAX_ARGS):
            raise _Unsupported("inputs")
        while len(refs) > _MAX_ARGS:
            refs = [f"{function}({','.join(refs[i:i + _MAX_ARGS])})" for i in range(0, len(refs), _MAX_ARGS)]
        return f"{function}({','.join(refs)})"

    def call(self, node: ast.Call) -> str:
        if not isinstance(node.func, ast.Name) or node.keywords:
            raise _Unsupported("call")
        f, args = node.func.id, node.args
        if f == "div" and len(args) >= 2:
            return f"({self.expr(args[0])}/{self.expr(args[1])})"
        if f == "pct" and len(args) >= 2:
            return f"({self.expr(args[0])}/{self.expr(args[1])}*100)"
        if f == "floor_int" and len(args) == 1:
            return f"INT({self.expr(args[0])})"
        if f == "whole_lots" and len(args) == 2:
            return f"INT({self.expr(args[0])}/{self.expr(args[1])})"
        if f in ("round_down", "round_half_up") and 1 <= len(args) <= 2:
            places = self.expr(args[1]) if len(args) == 2 else ("0" if f == "round_down" else "2")
            return f"{'ROUNDDOWN' if f == 'round_down' else 'ROUND'}({self.expr(args[0])},{places})"
        if f in ("max", "min") and len(args) == 1 and self.is_vararg(args[0]):
            return self.fold(_SAME_NAME[f])
        if f == "median" and len(args) == 1 and self.is_vararg(args[0]):
            return self.fold("MEDIAN")
        if f == "len" and len(args) == 1 and self.is_vararg(args[0]):
            return str(self.n)
        if f in _SAME_NAME and args and not (f == "max" and len(args) == 1):
            return f"{_SAME_NAME[f]}({','.join(self.expr(a) for a in args)})"
        if f == "Decimal" and len(args) == 1:
            return self.expr(args[0])
        if f == "sum" and args and self.is_vararg(args[0]):
            if len(args) == 2 and self.expr(args[1]) != "0":
                raise _Unsupported("sum start")
            return self.fold("SUM")
        raise _Unsupported(f"function {f}")


def _guarded(tr: _Translator, body: list[ast.stmt]) -> str:
    """A named function of guards and one return: each guard that raises becomes an IF around the result.

    CalcError -> #N/A (the metric is invalid); NotMeaningful -> "NM", as the bank's working shows it."""
    guards: list[tuple[str, str]] = []
    statements = [s for s in body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
    for statement in statements[:-1]:
        if not (isinstance(statement, ast.If) and not statement.orelse and len(statement.body) == 1
                and isinstance(statement.body[0], ast.Raise)):
            raise _Unsupported("statement")
        raised = statement.body[0].exc
        kind = raised.func.id if isinstance(raised, ast.Call) and isinstance(raised.func, ast.Name) else ""
        if kind not in ("CalcError", "NotMeaningful"):
            raise _Unsupported("raise")
        guards.append((tr.test(statement.test), '"NM"' if kind == "NotMeaningful" else "NA()"))
    if not statements or not isinstance(statements[-1], ast.Return) or statements[-1].value is None:
        raise _Unsupported("no return")
    text = tr.expr(statements[-1].value)
    for condition, outcome in reversed(guards):
        text = f"IF({condition},{outcome},{text})"
    return text


def excel_template(compute: Callable[..., object], n_inputs: int) -> str | None:
    """The Excel formula (without the leading '=') for a metric function, or None when it cannot be translated."""
    node = _function_node(compute)
    if node is None:
        return None
    params = [a.arg for a in node.args.args]
    vararg = node.args.vararg.arg if node.args.vararg else None
    if vararg is None and len(params) != n_inputs:
        return None
    if node.args.kwonlyargs or node.args.kwarg or node.args.defaults:
        return None
    translator = _Translator(compute, params, vararg, n_inputs)
    try:
        text = translator.expr(node.body) if isinstance(node, ast.Lambda) else _guarded(translator, node.body)
    except _Unsupported:
        return None
    return text[1:-1] if text.startswith("(") and _balanced_outer(text) else text


def _balanced_outer(text: str) -> bool:
    depth = 0
    for i, ch in enumerate(text):
        depth += ch == "("
        depth -= ch == ")"
        if depth == 0 and i < len(text) - 1:
            return False
    return depth == 0
