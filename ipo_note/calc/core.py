"""Exact arithmetic and the metric book (Data Document section 6: calculation standards).

Rules
- Decimal only. Money is held in rupees; display units (crore, lakh) are applied by the renderers.
- Nothing is rounded unless the formula itself rounds: whole lots, or the template's own ROUNDDOWN cells.
- Division by zero, a negative denominator and non-comparable periods raise CalcError. The metric book records
  them as INVALID metrics, so the reviewer sees the reason instead of a number.
- A loss makes a P/E "not meaningful" (NotMeaningful): shown as NM, never as a negative multiple.
- Every metric keeps its formula in words and every input with its lineage (field record, bank parameter,
  reviewer input, constant or another metric).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP, Context, Decimal, localcontext

from ipo_note.calc.xl import excel_template
from ipo_note.records import Basis, CalculatedMetricRecord, CheckRecord, MetricInput, MetricStatus

CTX = Context(prec=40)  # 40 significant digits: lakh-crore rupee amounts keep more than 20 decimal places
ZERO = Decimal(0)
ONE = Decimal(1)
HUNDRED = Decimal(100)
LAKH = Decimal(10) ** 5
CRORE = Decimal(10) ** 7
DAYS_IN_YEAR = Decimal(365)


class CalcError(ValueError):
    """The calculation is not valid for these inputs (Data Document 6). The message is shown to the reviewer."""


class NotMeaningful(ValueError):
    """The metric exists but has no meaningful value for these inputs (for example P/E on a loss)."""


# ----------------------------------------------------------------------------------------------- helpers


def div(numerator: Decimal, denominator: Decimal, what: str = "denominator", *, negative_ok: bool = False) -> Decimal:
    if denominator == 0:
        raise CalcError(f"division by zero: {what} is zero")
    if denominator < 0 and not negative_ok:
        raise CalcError(f"negative denominator: {what} is {denominator.normalize():f}")
    return numerator / denominator


def pct(numerator: Decimal, denominator: Decimal, what: str = "denominator") -> Decimal:
    """numerator ÷ denominator expressed in per cent (21.25 means 21.25%)."""
    return div(numerator, denominator, what) * HUNDRED


def floor_int(value: Decimal) -> Decimal:
    return value.to_integral_value(rounding=ROUND_FLOOR)


def whole_lots(shares: Decimal, lot: Decimal) -> Decimal:
    """Number of complete lots in a share quantity (rounded down, as an exchange allots)."""
    if lot <= 0:
        raise CalcError("lot size must be positive")
    return floor_int(shares / lot)


def round_down(value: Decimal, places: int = 0) -> Decimal:
    """Excel ROUNDDOWN: towards zero at the given number of decimal places."""
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_DOWN)


def round_half_up(value: Decimal, places: int = 2) -> Decimal:
    """Display rounding (Data Document 6: displayed values may be rounded; calculations are not)."""
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def ceil_places(value: Decimal, places: int = 2) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_CEILING)


def plain(value: Decimal | None) -> str:
    """A Decimal as plain digits (no exponent), trailing zeros removed; '-' for None."""
    if value is None:
        return "-"
    text = f"{value.normalize():f}"
    return text


# --------------------------------------------------------------------------------------------- quantities


@dataclass(frozen=True)
class Q:
    """A value used in a calculation, with its lineage. value None means the input is not usable."""

    value: Decimal | None
    ref: str
    name: str
    unit: str | None = None
    assumed: bool = False
    note: str | None = None  # why the value is missing, or a caveat (conflict, assumption)
    conflict: bool = False

    @property
    def ok(self) -> bool:
        return self.value is not None

    @property
    def amount(self) -> Decimal:
        """The value of an input that ``ok`` has already vouched for; an unusable one is an error, never a zero."""
        if self.value is None:
            raise CalcError(f"{self.name} is not available")
        return self.value

    def renamed(self, name: str) -> Q:
        return replace(self, name=name)

    def as_input(self) -> MetricInput:
        return MetricInput(name=self.name, ref=self.ref, value=self.value, unit=self.unit, assumed=self.assumed)


def const(value: Decimal | int | str, name: str, unit: str | None = None, *, ref: str | None = None, assumed: bool = True,
          note: str | None = None) -> Q:
    """A constant of a formula (a template convention or a reviewer default); assumed unless stated otherwise."""
    return Q(Decimal(value), ref or f"constant.{name.lower().replace(' ', '_')}", name, unit, assumed=assumed, note=note)


def missing(ref: str, name: str, unit: str | None = None, note: str = "not available") -> Q:
    return Q(None, ref, name, unit, note=note)


# -------------------------------------------------------------------------------------------- metric book


class MetricBook:
    """Collects calculated metrics and identity checks in a fixed order, so a run is reproducible."""

    def __init__(self) -> None:
        self.metrics: dict[str, CalculatedMetricRecord] = {}
        self.checks: dict[str, CheckRecord] = {}
        # Why each unusable metric could not be computed, traced back to the original missing input, so a
        # reviewer reads "application amount not entered by the reviewer", not "an intermediate metric failed".
        self.causes: dict[str, list[str]] = {}

    def _causes_of(self, unusable: Sequence[Q]) -> list[str]:
        causes: list[str] = []
        for q in unusable:
            source = q.ref[len("metric:"):] if q.ref.startswith("metric:") else None
            if source is not None and source in self.causes:
                causes += self.causes[source]
            else:
                causes.append(f"{q.name} {q.note or 'not available'}")
        return list(dict.fromkeys(causes))

    # ------------------------------------------------------------------ metrics

    def add(
        self,
        metric_id: str,
        name: str,
        *,
        unit: str,
        formula: str,
        inputs: Sequence[Q],
        compute: Callable[..., Decimal],
        basis: Basis = Basis.COMMON,
        period: str | None = None,
        note: str | None = None,
    ) -> Q:
        """Compute one metric from its inputs and record it; returns it as a Q for use in later formulas."""
        if metric_id in self.metrics:
            raise ValueError(f"metric {metric_id} computed twice")
        notes = [note] if note else []
        unusable = [q for q in inputs if q.value is None]
        value: Decimal | None = None
        if unusable:
            status = MetricStatus.NOT_COMPUTED
            self.causes[metric_id] = self._causes_of(unusable)
            notes.insert(0, "not computed: " + "; ".join(self.causes[metric_id]))
        else:
            try:
                with localcontext(CTX):
                    value = compute(*[q.value for q in inputs])
                status = MetricStatus.OK
            except NotMeaningful as exc:
                status, value = MetricStatus.NOT_MEANINGFUL, None
                notes.insert(0, f"not meaningful: {exc}")
                self.causes[metric_id] = [f"{name} is not meaningful ({exc})"]
            except CalcError as exc:
                status, value = MetricStatus.INVALID, None
                notes.insert(0, f"invalid: {exc}")
                self.causes[metric_id] = [f"{name} is invalid ({exc})"]
        assumed = [q.name for q in inputs if q.assumed and q.value is not None]
        if assumed:
            notes.append("assumed input: " + ", ".join(assumed))
        conflicted = [q.name for q in inputs if q.conflict]
        if conflicted:
            notes.append("provisional: input in conflict between sources (" + ", ".join(conflicted) + "); the reviewer decides")
        record = CalculatedMetricRecord(
            metric_id=metric_id,
            name=name,
            basis=basis,
            value=value,
            unit=unit,
            period=period,
            formula=formula,
            inputs=tuple(q.as_input() for q in inputs),
            status=status,
            note="; ".join(notes) or None,
            excel=excel_template(compute, len(inputs)),
        )
        self.metrics[metric_id] = record
        return self.q(metric_id)

    def q(self, metric_id: str, name: str | None = None) -> Q:
        """A stored metric as an input to another formula (unusable if it was not computed)."""
        record = self.metrics.get(metric_id)
        if record is None:
            return missing(f"metric:{metric_id}", name or metric_id, note="was not computed")
        usable = record.status is MetricStatus.OK and record.value is not None
        return Q(
            record.value if usable else None,
            f"metric:{metric_id}",
            name or record.name,
            record.unit,
            note=None if usable else f"is {record.status.value.replace('_', ' ')}"
            + (f" ({'; '.join(self.causes[metric_id])})" if metric_id in self.causes else ""),
            conflict=bool(record.note and "provisional:" in record.note),
        )

    def value(self, metric_id: str) -> Decimal | None:
        record = self.metrics.get(metric_id)
        return record.value if record is not None and record.status is MetricStatus.OK else None

    # ------------------------------------------------------------------- checks

    def check(
        self,
        check_id: str,
        description: str,
        expected: Q,
        actual: Q,
        *,
        tolerance: Decimal = ZERO,
        severity: str = "major",
        note: str | None = None,
        at_most: bool = False,
    ) -> CheckRecord:
        """Two ways of getting one number must agree within the tolerance. Missing inputs leave it unresolved.

        With at_most=True the check is an upper bound instead: actual must not exceed expected (plus tolerance).
        """
        if check_id in self.checks:
            raise ValueError(f"check {check_id} recorded twice")
        refs = (expected.ref, actual.ref)
        if expected.value is None or actual.value is None:
            absent = [q.name for q in (expected, actual) if q.value is None]
            record = CheckRecord(
                check_id=check_id, description=description, expected=expected.value, actual=actual.value,
                difference=None, tolerance=tolerance, passed=None, severity=severity, refs=refs,
                note="could not run: " + ", ".join(absent) + " not available" + (f"; {note}" if note else ""),
                unit=expected.unit or actual.unit,
            )
        else:
            with localcontext(CTX):
                difference = actual.value - expected.value
            record = CheckRecord(
                check_id=check_id, description=description, expected=expected.value, actual=actual.value,
                difference=difference, tolerance=tolerance,
                passed=(difference <= tolerance) if at_most else (abs(difference) <= tolerance), severity=severity,
                refs=refs, note=note, unit=expected.unit or actual.unit,
            )
        self.checks[check_id] = record
        return record

    # ------------------------------------------------------------------ output

    def fingerprint(self) -> str:
        """SHA-256 over every metric and check value: identical inputs must give an identical hash (R23)."""
        payload = {
            "metrics": {k: [plain(m.value), m.status.value, m.basis.value] for k, m in self.metrics.items()},
            "checks": {k: [plain(c.difference), c.passed] for k, c in self.checks.items()},
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
