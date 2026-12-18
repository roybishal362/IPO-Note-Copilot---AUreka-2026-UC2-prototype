"""A small, safe reader of spreadsheet formulas: which cells a formula uses, and what it gives when an input changes.

Reconciliation uses it to explain a difference by the reference working's own arithmetic ("the price-to-book
cell divides by a sum that includes the total issue size") and to show what the bank's formula gives once one
link is corrected. Only arithmetic is evaluated: numbers, percentages, cell references and ranges, + - * / ^,
and SUM, MIN, MAX, ABS, ROUND, ROUNDDOWN, ROUNDUP. Anything else (another function, an error such as #REF!, a
text cell used as a number) makes the evaluation return None rather than guess. Nothing is executed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP, ROUND_UP, Decimal, InvalidOperation, localcontext

from ipo_note.calc.core import CTX

MAX_RANGE = 2000  # cells; a larger range is not expanded
MAX_DEPTH = 60

_CELL = r"\$?([A-Z]{1,3})\$?(\d{1,7})"
_SHEET = r"(?:'((?:[^']|'')+)'|([A-Za-z_][\w.]*))!"
_TOKEN = re.compile(
    rf"\s*(?:(?P<ref>(?:{_SHEET})?{_CELL}(?::{_CELL})?)(?![\w(])"
    r"|(?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?%?)"
    r"|(?P<func>[A-Z][A-Z0-9.]*)\("
    r"|(?P<err>#[A-Z0-9/!?]+[!?]?)"
    r"|(?P<str>\"(?:[^\"]|\"\")*\")"
    r"|(?P<op><=|>=|<>|[-+*/^(),:=<>&%]))"
)


class FormulaError(ValueError):
    """The formula uses something this reader does not evaluate."""


def col_number(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + ord(ch) - 64
    return n


def col_letters(n: int) -> str:
    out = ""
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


@dataclass(frozen=True, order=True)
class CellRef:
    sheet: str
    ref: str  # A1 style, no dollars

    @property
    def row(self) -> int:
        return int(re.sub(r"[A-Z]", "", self.ref))

    @property
    def column(self) -> int:
        return col_number(re.sub(r"\d", "", self.ref))

    def __str__(self) -> str:  # for people: a sheet's trailing spaces are not shown
        return f"{self.sheet.strip()}!{self.ref}"

    @classmethod
    def parse(cls, text: str, default_sheet: str | None = None) -> CellRef:
        """'Sheet name!B5', "'Sheet name'!B5" or 'B5' (with a default sheet). Sheet names may hold spaces."""
        if "!" in text:
            sheet, _, ref = text.rpartition("!")
            if sheet.startswith("'") and sheet.endswith("'"):
                sheet = sheet[1:-1].replace("''", "'")
        elif default_sheet is not None:
            sheet, ref = default_sheet, text
        else:
            raise ValueError(f"{text!r} names no sheet")
        ref = ref.replace("$", "").strip().upper()
        if not re.fullmatch(r"[A-Z]{1,3}\d{1,7}", ref):
            raise ValueError(f"{text!r} is not a cell reference")
        return cls(sheet, ref)


def _expand(sheet: str, c1: str, r1: str, c2: str | None, r2: str | None) -> list[CellRef]:
    if c2 is None or r2 is None:
        return [CellRef(sheet, f"{c1}{int(r1)}")]
    a, b = sorted((col_number(c1), col_number(c2)))
    lo, hi = sorted((int(r1), int(r2)))
    if (b - a + 1) * (hi - lo + 1) > MAX_RANGE:
        raise FormulaError("range too large to expand")
    return [CellRef(sheet, f"{col_letters(c)}{r}") for r in range(lo, hi + 1) for c in range(a, b + 1)]


def _tokens(formula: str) -> list[tuple[str, str, re.Match[str]]]:
    text = formula[1:] if formula.startswith("=") else formula
    out: list[tuple[str, str, re.Match[str]]] = []
    pos = 0
    while pos < len(text):
        if text[pos:].strip() == "":
            break
        match = _TOKEN.match(text, pos)
        if match is None or match.end() == pos:
            raise FormulaError(f"cannot read the formula near {text[pos:pos + 12]!r}")
        kind = match.lastgroup or ""
        out.append((kind, match.group(kind), match))
        pos = match.end()
    return out


def references(formula: str, sheet: str) -> list[CellRef]:
    """Every cell the formula reads (ranges expanded); unreadable formulas give what could be read."""
    found: list[CellRef] = []
    try:
        tokens = _tokens(formula)
    except FormulaError:
        tokens = []
    for kind, _text, match in tokens:
        if kind != "ref":
            continue
        quoted, bare, c1, r1, c2, r2 = match.group(2, 3, 4, 5, 6, 7)
        target = quoted.replace("''", "'") if quoted else bare or sheet
        try:
            found += _expand(target, c1, r1, c2, r2)
        except FormulaError:
            continue
    return list(dict.fromkeys(found))


def has_error_reference(formula: str) -> bool:
    return "#REF!" in formula.upper()


# ------------------------------------------------------------------------------------------ evaluation

Lookup = Callable[[CellRef], Decimal | str | bool | None]


def _round(mode: str) -> Callable[..., Decimal]:
    rounding = {"ROUND": ROUND_HALF_UP, "ROUNDDOWN": ROUND_DOWN, "ROUNDUP": ROUND_UP}[mode]

    def apply(value: Decimal, places: Decimal = Decimal(0)) -> Decimal:
        digits = int(places)
        return value.quantize(Decimal(1).scaleb(-digits), rounding=rounding)

    return apply


def _floor_or_ceiling(rounding: str) -> Callable[..., Decimal]:
    def apply(value: Decimal, significance: Decimal = Decimal(1)) -> Decimal:
        if significance == 0:
            return Decimal(0)
        return (value / significance).to_integral_value(rounding=rounding) * significance

    return apply


_FUNCTIONS: dict[str, Callable[..., Decimal]] = {
    "SUM": lambda *v: sum(v, Decimal(0)),
    "MIN": lambda *v: min(v),
    "MAX": lambda *v: max(v),
    "ABS": lambda v: abs(v),
    "ROUND": _round("ROUND"),
    "ROUNDDOWN": _round("ROUNDDOWN"),
    "ROUNDUP": _round("ROUNDUP"),
    "FLOOR": _floor_or_ceiling(ROUND_FLOOR),
    "CEILING": _floor_or_ceiling(ROUND_CEILING),
}
_RANGE_FUNCTIONS = {"SUM", "MIN", "MAX"}


class _Parser:
    """Recursive descent over the token list; returns a Decimal or raises FormulaError."""

    def __init__(self, tokens: list[tuple[str, str, re.Match[str]]], sheet: str,
                 cell: Callable[[CellRef, bool], Decimal]):
        self.tokens = tokens
        self.i = 0
        self.sheet = sheet
        self.cell = cell

    def peek(self) -> tuple[str, str] | None:
        if self.i < len(self.tokens):
            kind, text, _ = self.tokens[self.i]
            return kind, text
        return None

    def take(self) -> tuple[str, str, re.Match[str]]:
        token = self.tokens[self.i]
        self.i += 1
        return token

    def expect(self, text: str) -> None:
        token = self.peek()
        if token is None or token[1] != text:
            raise FormulaError(f"expected {text!r}")
        self.i += 1

    def parse(self) -> Decimal:
        value = self.comparison()
        if self.peek() is not None:
            raise FormulaError("unexpected text after the formula")
        return value

    def comparison(self) -> Decimal:
        left = self.additive()
        token = self.peek()
        if token is not None and token[0] == "op" and token[1] in ("=", "<", ">", "<=", ">=", "<>"):
            raise FormulaError("comparisons are not evaluated")
        return left

    def additive(self) -> Decimal:
        value = self.term()
        while (token := self.peek()) is not None and token[0] == "op" and token[1] in ("+", "-"):
            self.take()
            right = self.term()
            value = value + right if token[1] == "+" else value - right
        return value

    def term(self) -> Decimal:
        value = self.power()
        while (token := self.peek()) is not None and token[0] == "op" and token[1] in ("*", "/"):
            self.take()
            right = self.power()
            if token[1] == "*":
                value = value * right
            else:
                if right == 0:
                    raise FormulaError("division by zero")
                value = value / right
        return value

    def power(self) -> Decimal:
        value = self.unary()
        while (token := self.peek()) is not None and token == ("op", "^"):
            self.take()
            exponent = self.unary()
            try:
                value = value ** exponent
            except (InvalidOperation, ArithmeticError) as exc:
                raise FormulaError("power not defined") from exc
        return value

    def unary(self) -> Decimal:
        token = self.peek()
        if token is not None and token[0] == "op" and token[1] in ("+", "-"):
            self.take()
            value = self.unary()
            return -value if token[1] == "-" else value
        value = self.primary()
        while (nxt := self.peek()) is not None and nxt == ("op", "%"):
            self.take()
            value = value / 100
        return value

    def arguments(self, name: str) -> list[Decimal]:
        values: list[Decimal] = []
        if self.peek() == ("op", ")"):
            self.take()
            return values
        while True:
            token = self.peek()
            if token is not None and token[0] == "ref" and name in _RANGE_FUNCTIONS:
                _, _, match = self.tokens[self.i]
                if match.group(6) is not None:  # a range: every numeric cell counts, blanks and text are skipped
                    self.take()
                    quoted, bare, c1, r1, c2, r2 = match.group(2, 3, 4, 5, 6, 7)
                    target = quoted.replace("''", "'") if quoted else bare or self.sheet
                    for ref in _expand(target, c1, r1, c2, r2):
                        try:
                            values.append(self.cell(ref, True))
                        except _NotNumber:
                            continue  # blanks and text in a range are skipped, as in a spreadsheet
                    nxt = self.peek()
                    if nxt == ("op", ","):
                        self.take()
                        continue
                    self.expect(")")
                    return values
            values.append(self.comparison())
            nxt = self.peek()
            if nxt == ("op", ","):
                self.take()
                continue
            self.expect(")")
            return values

    def primary(self) -> Decimal:
        if self.i >= len(self.tokens):
            raise FormulaError("the formula ends early")
        kind, text, match = self.take()
        if kind == "num":
            if text.endswith("%"):
                return Decimal(text[:-1]) / 100
            return Decimal(text)
        if kind == "ref":
            if match.group(6) is not None:
                raise FormulaError("a range outside a function")
            quoted, bare, c1, r1 = match.group(2, 3, 4, 5)
            target = quoted.replace("''", "'") if quoted else bare or self.sheet
            try:
                return self.cell(CellRef(target, f"{c1}{int(r1)}"), False)
            except _NotNumber as exc:
                raise FormulaError(str(exc)) from exc
        if kind == "func":
            name = text.upper()
            if name not in _FUNCTIONS:
                raise FormulaError(f"function {name} is not evaluated")
            args = self.arguments(name)
            if not args and name != "SUM":
                raise FormulaError(f"{name} without arguments")
            try:
                return _FUNCTIONS[name](*args)
            except (TypeError, ValueError, InvalidOperation) as exc:
                raise FormulaError(f"{name}: {exc}") from exc
        if kind == "op" and text == "(":
            value = self.comparison()
            self.expect(")")
            return value
        if kind == "err":
            raise FormulaError(f"the formula contains the error {text}")
        raise FormulaError(f"cannot evaluate {text!r}")


class _NotNumber(ValueError):
    pass


class Evaluator:
    """Re-evaluates a workbook's formulas with some cells replaced, reusing stored values wherever nothing changed."""

    def __init__(self, formula_of: Callable[[CellRef], str | None], value_of: Lookup):
        self.formula_of = formula_of
        self.value_of = value_of

    def depends_on(self, cell: CellRef, targets: set[CellRef], _seen: set[CellRef] | None = None,
                   _memo: dict[CellRef, bool] | None = None) -> bool:
        memo = {} if _memo is None else _memo
        seen = set() if _seen is None else _seen
        if cell in targets:
            return True
        if cell in memo:
            return memo[cell]
        if cell in seen or len(seen) > 5000:
            return False
        seen.add(cell)
        formula = self.formula_of(cell)
        result = bool(formula) and any(self.depends_on(ref, targets, seen, memo)
                                       for ref in references(formula or "", cell.sheet))
        memo[cell] = result
        return result

    def evaluate(self, cell: CellRef, overrides: Mapping[CellRef, Decimal]) -> Decimal | None:
        """The cell's value once `overrides` replace some inputs; None when the chain cannot be evaluated."""
        targets = set(overrides)
        memo: dict[CellRef, bool] = {}
        cache: dict[CellRef, Decimal] = {}

        def number(ref: CellRef, depth: int, in_range: bool = False) -> Decimal:
            if ref in overrides:
                return overrides[ref]
            if ref in cache:
                return cache[ref]
            formula = self.formula_of(ref)
            raw = self.value_of(ref)
            if formula and (raw is None or self.depends_on(ref, targets, None, memo)):
                if depth > MAX_DEPTH:
                    raise FormulaError("formula chain too deep")
                result = _evaluate(formula, ref.sheet, lambda r, rng: number(r, depth + 1, rng))
                cache[ref] = result
                return result
            if raw is None:
                if in_range:
                    raise _NotNumber(f"{ref} is blank")
                return Decimal(0)  # a blank cell used on its own counts as zero, as in a spreadsheet
            if isinstance(raw, bool) or not isinstance(raw, Decimal):
                raise _NotNumber(f"{ref} does not hold a number")
            return raw

        try:
            with localcontext(CTX):
                return number(cell, 0)
        except (FormulaError, _NotNumber, InvalidOperation, ArithmeticError, RecursionError):
            return None


def _evaluate(formula: str, sheet: str, cell: Callable[[CellRef, bool], Decimal]) -> Decimal:
    return _Parser(_tokens(formula), sheet, cell).parse()


def evaluate_formula(formula: str, sheet: str, values: Mapping[CellRef, Decimal | None]) -> Decimal | None:
    """Evaluate one formula over given cell values; None when it uses anything this reader does not evaluate."""

    def cell(ref: CellRef, in_range: bool) -> Decimal:
        value = values.get(ref)
        if value is None:
            if in_range:
                raise _NotNumber(f"{ref} is blank")
            return Decimal(0)
        return value

    try:
        with localcontext(CTX):
            return _evaluate(formula, sheet, cell)
    except (FormulaError, _NotNumber, InvalidOperation, ArithmeticError):
        return None
