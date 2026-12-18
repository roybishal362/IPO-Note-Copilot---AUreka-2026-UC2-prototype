"""The reference map: where the bank's own working, note and exposure deck state each value the product computes.

A bank keeps one template for its IPO workings and one layout for its notes, so the map is written once per
template, at onboarding, and checked on every run. A cell item can name the label its row must carry; when a
template changes and the label no longer matches, the item is reported as "template changed" instead of being
compared with the wrong cell. The map says only where to look and what to compare with: every difference, and
every explanation of it, comes from the documents and the product's own calculations.

What a reference value is compared with (`ours`):

    issue.size@cap                    a calculated metric (the default)
    fact:rhp.net_worth@latest_fy      a fact; period selectors latest_fy, prev_fy and latest (any period)
    bank:net_worth                    a bank parameter (bank:exposure.capital_market_all_forms, ...)
    policy:MB-PROFIT.years            a number in the policy
"""

from __future__ import annotations

from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from ipo_note.records import Frozen

_ID = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$"
# An id, a period after '@' and a row name after '#' (row names come from documents: D’Souza, R&D, (India)).
_OURS = r"^(?:(?:metric|fact|bank|policy):)?[A-Za-z0-9_][A-Za-z0-9_.@:\- ]{0,80}(?:#[^\n\r]{1,160})?$"
Severity = Literal["major", "minor", "info"]


class Scale(str, Enum):
    """The unit the reference prints a value in, relative to the product's unit for it."""

    UNIT = "unit"
    CRORE = "crore"
    LAKH = "lakh"
    MILLION = "million"
    FRACTION = "fraction"  # 0.2125 in the reference is 21.25 percent in the product

    @property
    def factor(self) -> Decimal:
        return {"unit": Decimal(1), "crore": Decimal(10) ** 7, "lakh": Decimal(10) ** 5,
                "million": Decimal(10) ** 6, "fraction": Decimal(100)}[self.value]

    @property
    def suffix(self) -> str:
        return {"unit": "", "crore": " crore", "lakh": " lakh", "million": " million", "fraction": ""}[self.value]


class Target(Frozen):
    """What one reference number is compared with, and how closely."""

    ours: str = Field(pattern=_OURS)
    also: tuple[Annotated[str, Field(pattern=_OURS)], ...] = ()  # the same quantity on other bases
    scale: Scale = Scale.UNIT
    tolerance: Decimal | None = Field(default=None, ge=0)  # reference units; the section default otherwise
    immaterial: Decimal | None = Field(default=None, ge=0)  # reference units; differences up to this are noted only
    whole_lots: bool = False  # the value is a number of shares that must be whole lots
    severity: Severity | None = None  # replaces the default severity of a difference


class Locator(Frozen):
    """A note table: its first row matches every header pattern, and the paragraph before it matches `heading`."""

    header: tuple[str, ...] = ()
    heading: str | None = None

    @model_validator(mode="after")
    def _something(self) -> Locator:
        if not self.header and not self.heading:
            raise ValueError("a table locator needs header patterns or a heading pattern")
        return self


class _Item(Frozen):
    id: str = Field(pattern=_ID)
    label: str = Field(min_length=3, max_length=120)


class CellItem(_Item, Target):
    """A number in one cell of the working."""

    type: Literal["cell"] = "cell"
    at: str = Field(min_length=3, max_length=80)
    row_label: str | None = None  # a pattern the row's label must match (template drift guard)


class TextValue(Target):
    group: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,30}$")


class TextItem(_Item):
    """Numbers written inside text: a working cell, a note table cell, or the whole note or deck."""

    type: Literal["text"] = "text"
    at: str | None = None  # working: the cell that holds the text
    table: Locator | None = None  # note: the table ...
    row: str | None = None  # ... the row whose first cell matches this pattern ...
    column: int = Field(default=1, ge=0, le=30)  # ... and the column holding the text
    pattern: str = Field(min_length=3)  # a regular expression with named groups
    values: tuple[TextValue, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _groups(self) -> TextItem:
        import re

        try:
            compiled = re.compile(self.pattern)
        except re.error as exc:
            raise ValueError(f"pattern does not compile: {exc}") from exc
        missing = [v.group for v in self.values if v.group not in compiled.groupindex]
        if missing:
            raise ValueError(f"the pattern has no group named {', '.join(missing)}")
        return self


class TableCell(_Item, Target):
    """A number in a note table, found by its row label and its column header."""

    type: Literal["table_cell"] = "table_cell"
    table: Locator
    row: str
    column: str  # a pattern for the column header


class Column(Target):
    header: str  # a pattern for the column header; `ours` names a table field, the row name is appended
    # What the issuer's own row is compared with when the RHP prints NA for it (an unlisted issuer has no market
    # P/E in the RHP's peer table, but the note shows one at the offer price).
    issuer: str | None = Field(default=None, pattern=_OURS)


class NamedRows(_Item):
    """A note table whose rows are named (companies in a peer table), compared column by column with the RHP."""

    type: Literal["rows_by_name"] = "rows_by_name"
    table: Locator
    issuer_row: str = "Our Company"  # what the RHP calls the issuer's own row
    columns: tuple[Column, ...] = Field(min_length=1)


class Line(Target):
    row: str  # a pattern for the line's label; `ours` names a periodic field or metric, the period is appended


class PeriodRows(_Item):
    """A note table with periods across and line items down (key financials)."""

    type: Literal["rows_by_period"] = "rows_by_period"
    table: Locator
    lines: tuple[Line, ...] = Field(min_length=1)


class Directors(_Item):
    """The note's list of directors, compared name by name with the RHP's designations."""

    type: Literal["directors"] = "directors"
    table: Locator
    name: str = "name"
    designation: str = "designation"
    ours: str = "rhp.directors"


class PolicyQuote(_Item):
    """The working's quotation of a policy rule, compared with the number in the policy itself."""

    type: Literal["policy_quote"] = "policy_quote"
    at: str = Field(min_length=3, max_length=80)
    test: str = Field(min_length=2, max_length=40)
    param: str = "years"


class DeckRatio(_Item):
    """A percentage stated in the exposure deck, recomputed from the deck's own amount and the bank's capital."""

    type: Literal["deck_ratio"] = "deck_ratio"
    percent: str  # pattern with a group 'pct'
    amount: str  # pattern with a group 'amount' and, optionally, 'date'
    scale: Scale = Scale.CRORE
    denominator: str = Field(default="bank:net_worth", pattern=_OURS)
    also: tuple[Annotated[str, Field(pattern=_OURS)], ...] = ("bank:paid_up_capital_and_reserves", "bank:capital_funds")
    compare_amount: str | None = Field(default="bank:exposure.capital_market_all_forms", pattern=_OURS)
    tolerance: Decimal = Field(default=Decimal("0.01"), ge=0)  # percentage points


WorkingItem = Annotated[CellItem | TextItem | PolicyQuote, Field(discriminator="type")]
NoteItem = Annotated[TextItem | TableCell | NamedRows | PeriodRows | Directors, Field(discriminator="type")]
DeckItem = Annotated[DeckRatio | TextItem, Field(discriminator="type")]


class _Section(Frozen):
    tolerance: Decimal = Field(default=Decimal("0.000001"), ge=0)
    immaterial: Decimal = Field(default=Decimal("0.01"), ge=0)


class WorkingMap(_Section):
    sheets: tuple[str, ...] = ()  # sheets the template must have
    items: tuple[WorkingItem, ...] = ()
    integrity: bool = True  # scan the working for broken references, mislabelled rates and typed-in constants

    @field_validator("items", mode="before")
    @classmethod
    def _cells_by_default(cls, value: object) -> object:
        """A working item without a type is a cell: most of a working map is cells."""
        if isinstance(value, list | tuple):
            return [({**v, "type": "cell"} if isinstance(v, dict) and "type" not in v else v) for v in value]
        return value


class NoteMap(_Section):
    tolerance: Decimal = Field(default=Decimal("0.01"), ge=0)  # notes print two decimals, often truncated
    items: tuple[NoteItem, ...] = ()


class DeckMap(_Section):
    tolerance: Decimal = Field(default=Decimal("0.01"), ge=0)
    items: tuple[DeckItem, ...] = ()


class ReferenceMap(Frozen):
    version: Literal[1] = 1
    template: str = Field(min_length=3, max_length=120)  # the template this map describes
    working: WorkingMap | None = None
    note: NoteMap | None = None
    deck: DeckMap | None = None
    cross_documents: bool = True  # compare the rating rationale's figures with the RHP's

    @model_validator(mode="after")
    def _unique_ids(self) -> ReferenceMap:
        ids: list[str] = []
        for section in (self.working, self.note, self.deck):
            if section is not None:
                ids += [item.id for item in section.items]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"item ids appear twice: {', '.join(dupes)}")
        return self

    @field_validator("template")
    @classmethod
    def _one_line(cls, value: str) -> str:
        if "\n" in value:
            raise ValueError("the template name must be one line")
        return value


def load_reference_map(path: Path) -> tuple[ReferenceMap, str]:
    """Read and check a reference map; returns it with the SHA-256 of the file."""
    from ipo_note.config.loader import _validate, read_yaml

    data, sha = read_yaml(path)
    return _validate(ReferenceMap, data, path), sha
