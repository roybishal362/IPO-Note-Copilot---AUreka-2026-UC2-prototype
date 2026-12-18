"""Financial ratios on the restated figures (Data Document 4.2), period by period.

- Margins use revenue from operations as the denominator (Data Document: "EBITDA / Revenue", "PAT / Revenue").
  Offer documents often print PAT margin on total income; that basis is computed too, so the stated figure can
  be reconciled and the basis named.
- Growth and CAGR compare full fiscal years only; a stub period is never compared with a year or annualised.
- RoNW is computed on closing and on average net worth, the basis stated in each metric.
- Leverage and cash: borrowings, net debt, debt to equity, interest cover, cash conversion and working-capital days
  come from the summary statements, period by period. A dash in a statement is nil; a missing row is not. Ratios
  that divide by a loss (operating cash flow to a negative PAT) are not computed: their sign would mislead.
- The statements are checked against their own identities: total assets equal net worth plus total liabilities,
  the three cash flows add up to the change in cash, and opening cash plus that change equals closing cash.
"""

from __future__ import annotations

from decimal import Decimal

from ipo_note.calc.core import HUNDRED, ONE, ZERO, CalcError, MetricBook, Q, const, div, missing
from ipo_note.calc.inputs import CalcInputs, PeriodLabel
from ipo_note.records import Basis


def compute_financials(book: MetricBook, x: CalcInputs) -> None:
    revenue = x.series("rhp.revenue")
    total_income = x.series("rhp.total_income")
    pat = x.series("rhp.pat")
    ebitda = x.series("rhp.ebitda")
    net_worth = x.series("rhp.net_worth")

    for period, rev in revenue.items():
        label = period.label
        suffix = "" if period.fiscal_year else " (stub period, not annualised)"
        if period in ebitda:
            book.add(f"fin.ebitda_margin@{label}", "EBITDA margin", basis=Basis.STANDARD, unit="percent", period=label,
                     formula="EBITDA ÷ revenue from operations × 100", inputs=[ebitda[period], rev],
                     compute=lambda e, r: div(e, r, "revenue") * HUNDRED, note=suffix.strip(" ()") or None)
        if period in pat:
            book.add(f"fin.pat_margin@{label}", "PAT margin", basis=Basis.STANDARD, unit="percent", period=label,
                     formula="PAT ÷ revenue from operations × 100", inputs=[pat[period], rev],
                     compute=lambda p, r: div(p, r, "revenue") * HUNDRED, note=suffix.strip(" ()") or None)
            if period in total_income:
                book.add(f"fin.pat_margin_on_total_income@{label}", "PAT margin on total income", basis=Basis.STANDARD,
                         unit="percent", period=label, formula="PAT ÷ total income × 100",
                         inputs=[pat[period], total_income[period]],
                         compute=lambda p, t: div(p, t, "total income") * HUNDRED,
                         note="basis often used by offer documents; shown to reconcile the stated margin")

    _growth(book, "revenue", "Revenue growth", revenue)
    _growth(book, "pat", "PAT growth", pat)
    _cagr(book, "revenue", "Revenue CAGR", revenue)
    _cagr(book, "pat", "PAT CAGR", pat)
    _ronw(book, pat, net_worth)
    _profit_years(book, pat)
    _debt_and_cash(book, x)
    _identities(book, x)
    _enterprise_value(book, x)


def _full_years(series: dict[PeriodLabel, Q]) -> list[tuple[PeriodLabel, Q]]:
    return [(p, q) for p, q in series.items() if p.fiscal_year]


def _growth(book: MetricBook, key: str, name: str, series: dict[PeriodLabel, Q]) -> None:
    years = _full_years(series)
    for (prev_p, prev_q), (cur_p, cur_q) in zip(years, years[1:]):
        if cur_p.end.year - prev_p.end.year != 1:
            continue  # not consecutive: no year-on-year growth
        book.add(f"fin.{key}_growth@{cur_p.label}", name, basis=Basis.STANDARD, unit="percent", period=cur_p.label,
                 formula=f"({cur_p.label} ÷ {prev_p.label} − 1) × 100", inputs=[cur_q, prev_q],
                 compute=lambda cur, prev: (div(cur, prev, f"{prev_p.label} value") - ONE) * HUNDRED)


def _cagr(book: MetricBook, key: str, name: str, series: dict[PeriodLabel, Q]) -> None:
    years = [(p, q) for p, q in _full_years(series) if q.ok]
    if len(years) < 2:
        return
    (first_p, first_q), (last_p, last_q) = years[0], years[-1]
    span = last_p.end.year - first_p.end.year

    def cagr(end: Decimal, begin: Decimal, n: Decimal) -> Decimal:
        if begin <= 0 or end <= 0:
            raise CalcError("CAGR needs positive beginning and ending values")
        return ((end / begin) ** (ONE / n) - ONE) * HUNDRED

    book.add(f"fin.{key}_cagr@{first_p.label}-{last_p.label}", name, basis=Basis.STANDARD, unit="percent",
             period=f"{first_p.label}-{last_p.label}",
             formula=f"(({last_p.label} ÷ {first_p.label}) ^ (1 ÷ {span}) − 1) × 100",
             inputs=[last_q, first_q, const(span, "years", "years", ref="period.years", assumed=False)], compute=cagr)


def _ronw(book: MetricBook, pat: dict[PeriodLabel, Q], net_worth: dict[PeriodLabel, Q]) -> None:
    ordered = list(net_worth.items())
    for period, p in pat.items():
        if period not in net_worth:
            continue
        label = period.label
        stub = "" if period.fiscal_year else "stub period, not annualised"
        book.add(f"fin.ronw_closing@{label}", "Return on net worth (closing)", basis=Basis.STANDARD, unit="percent",
                 period=label, formula="PAT ÷ closing net worth × 100", inputs=[p, net_worth[period]],
                 compute=lambda e, nw: div(e, nw, "closing net worth") * HUNDRED, note=stub or None)
        if not period.fiscal_year:
            continue
        previous = [(np, nq) for np, nq in ordered if np.fiscal_year and np.end.year == period.end.year - 1]
        if previous:
            book.add(f"fin.ronw_average@{label}", "Return on net worth (average)", basis=Basis.STANDARD,
                     unit="percent", period=label, formula="PAT ÷ average of opening and closing net worth × 100",
                     inputs=[p, net_worth[period], previous[0][1]],
                     compute=lambda e, close, open_: div(e, (close + open_) / 2, "average net worth") * HUNDRED)


def _profit_years(book: MetricBook, pat: dict[PeriodLabel, Q]) -> None:
    """Consecutive profitable full fiscal years, counting back from the latest (for the profitability rule)."""
    years = _full_years(pat)
    if not years:
        return
    inputs = [q for _, q in reversed(years)]

    def streak(*values: Decimal) -> Decimal:
        count = 0
        for value in values:
            if value <= 0:
                break
            count += 1
        return Decimal(count)

    book.add("fin.profitable_years", "Consecutive profitable fiscal years (latest first)", basis=Basis.STANDARD,
             unit="years", formula="count of full fiscal years with PAT above zero, from the latest backwards",
             inputs=inputs, compute=streak,
             note="years read: " + ", ".join(p.label for p, _ in reversed(years)))


# ------------------------------------------------------------------------------------- leverage and cash

_NIL = "is printed as not applicable in the source"


def _nil(q: Q) -> Q:
    """A dash on a statement line is nil (no borrowings that year), so it counts as zero in a sum."""
    if q.value is None and q.note == _NIL:
        return Q(ZERO, q.ref, q.name, q.unit, note="printed as a dash (nil)")
    return q


def _get(series: dict[PeriodLabel, Q], period: PeriodLabel, field_id: str, name: str) -> Q:
    return series.get(period) or missing(f"{field_id}@{period.label}", f"{name} {period.label}", "rupee",
                                         "row not found in the summary statements")


def _debt_and_cash(book: MetricBook, x: CalcInputs) -> None:
    long_term, short_term = x.series("rhp.borrowings_long_term"), x.series("rhp.borrowings_short_term")
    cash, other_bank = x.series("rhp.cash_and_bank"), x.series("rhp.other_bank_balances")
    net_worth, revenue, pat = x.series("rhp.net_worth"), x.series("rhp.revenue"), x.series("rhp.pat")
    ebitda, finance, pbt = x.series("rhp.ebitda"), x.series("rhp.finance_costs"), x.series("rhp.pbt")
    cfo = x.series("rhp.cfo")
    inventories, receivables = x.series("rhp.inventories"), x.series("rhp.trade_receivables")
    contingent = x.series("rhp.contingent_liabilities")

    for period in sorted(set(long_term) | set(short_term)):
        label = period.label
        borrowings = book.add(
            f"fin.total_borrowings@{label}", "Total borrowings", basis=Basis.STANDARD, unit="rupee", period=label,
            formula="long-term borrowings + short-term borrowings (a dash is nil; lease liabilities are not included)",
            inputs=[_nil(_get(long_term, period, "rhp.borrowings_long_term", "long-term borrowings")),
                    _nil(_get(short_term, period, "rhp.borrowings_short_term", "short-term borrowings"))],
            compute=lambda long_debt, short_debt: long_debt + short_debt)
        book.add(f"fin.net_debt@{label}", "Net debt", basis=Basis.STANDARD, unit="rupee", period=label,
                 formula="total borrowings − cash and bank balances − other bank balances",
                 inputs=[borrowings, _nil(_get(cash, period, "rhp.cash_and_bank", "cash and bank balances")),
                         _nil(_get(other_bank, period, "rhp.other_bank_balances", "other bank balances"))],
                 compute=lambda debt, cash_balance, bank_balance: debt - cash_balance - bank_balance)
        if period in net_worth:
            book.add(f"fin.debt_to_equity@{label}", "Debt to equity", basis=Basis.STANDARD, unit="times", period=label,
                     formula="total borrowings ÷ net worth", inputs=[borrowings, net_worth[period]],
                     compute=lambda debt, equity: div(debt, equity, "net worth"))

    for period, cost in finance.items():
        label = period.label
        if period in ebitda:
            book.add(f"fin.interest_coverage@{label}", "Interest coverage (EBITDA ÷ finance costs)",
                     basis=Basis.STANDARD, unit="times", period=label, formula="EBITDA ÷ finance costs",
                     inputs=[ebitda[period], cost], compute=lambda operating_profit, interest: div(
                         operating_profit, interest, "finance costs"))
        if period in pbt:
            book.add(f"fin.ebit_interest_coverage@{label}", "Interest coverage (EBIT ÷ finance costs)",
                     basis=Basis.STANDARD, unit="times", period=label,
                     formula="(profit before tax + finance costs) ÷ finance costs", inputs=[pbt[period], cost],
                     compute=lambda before_tax, interest_cost: div(before_tax + interest_cost, interest_cost,
                                                                   "finance costs"))

    for period, operating_cash in cfo.items():
        label = period.label
        profit = pat.get(period)
        if profit is not None and profit.value is not None and profit.value > 0:
            book.add(f"fin.cfo_to_pat@{label}", "Operating cash flow to PAT", basis=Basis.STANDARD, unit="times",
                     period=label, formula="net cash from operating activities ÷ restated PAT",
                     inputs=[operating_cash, profit],
                     compute=lambda cash_from_operations, profit_after_tax: div(cash_from_operations,
                                                                                profit_after_tax, "PAT"))
        earnings = ebitda.get(period)
        if earnings is not None and earnings.value is not None and earnings.value > 0:
            book.add(f"fin.cfo_to_ebitda@{label}", "Operating cash flow to EBITDA", basis=Basis.STANDARD,
                     unit="times", period=label, formula="net cash from operating activities ÷ EBITDA",
                     inputs=[operating_cash, earnings],
                     compute=lambda operating_cash_flow, operating_earnings: div(operating_cash_flow,
                                                                                 operating_earnings, "EBITDA"))

    for period, sales in revenue.items():
        if not period.fiscal_year:
            continue  # a stub period's revenue would overstate days
        label = period.label
        if period in inventories:
            book.add(f"fin.inventory_days@{label}", "Inventory (days of revenue)", basis=Basis.STANDARD, unit="days",
                     period=label, formula="inventories ÷ revenue from operations × 365",
                     inputs=[inventories[period], sales],
                     compute=lambda stock, turnover: div(stock, turnover, "revenue") * 365)
        if period in receivables:
            book.add(f"fin.receivable_days@{label}", "Trade receivables (days of revenue)", basis=Basis.STANDARD,
                     unit="days", period=label, formula="trade receivables ÷ revenue from operations × 365",
                     inputs=[receivables[period], sales],
                     compute=lambda debtors, sales_revenue: div(debtors, sales_revenue, "revenue") * 365)

    for period, amount in contingent.items():
        if period in net_worth:
            label = period.label
            book.add(f"fin.contingent_to_net_worth@{label}", "Contingent liabilities as a share of net worth",
                     basis=Basis.STANDARD, unit="percent", period=label,
                     formula="contingent liabilities not provided for ÷ net worth × 100",
                     inputs=[amount, net_worth[period]],
                     compute=lambda contingent_amount, worth: div(contingent_amount, worth, "net worth") * HUNDRED)


_LAKH, _CRORE = Decimal(100_000), Decimal(10) ** 7


def _step(value: Decimal) -> Decimal:
    """The rounding step a printed figure shows, in rupees: ₹10,000 for ₹ million to two decimals, ₹1 lakh for ₹ crore
    to two decimals (capped at ₹1 crore)."""
    step, magnitude = Decimal(1), abs(value)
    while step < _CRORE and magnitude % (step * 10) == 0:
        step *= 10
    return step


def _tolerance(*figures: Q) -> Decimal:
    """Statements print rounded figures, so an identity can miss by half a printed step on each figure it uses. The
    step is the finest one the figures show (a round figure hides it); the tolerance is never below ₹1 lakh. A
    misread row or a misprint is far larger than this."""
    values = [q.value for q in figures if q.value]  # a zero or a missing figure shows no step
    if not values:
        return _LAKH
    return max(_LAKH, min(_step(v) for v in values) * len(figures) / 2)


def _identities(book: MetricBook, x: CalcInputs) -> None:
    net_worth, liabilities, assets = (x.series("rhp.net_worth"), x.series("rhp.total_liabilities"),
                                      x.series("rhp.total_assets"))
    cfo, cfi, cff = x.series("rhp.cfo"), x.series("rhp.cfi"), x.series("rhp.cff")
    change, opening, closing = (x.series("rhp.net_change_in_cash"), x.series("rhp.cash_opening"),
                                x.series("rhp.cash_closing"))
    for period, total in assets.items():
        if period in net_worth and period in liabilities:
            label = period.label
            both = book.add(f"fin.equity_and_liabilities@{label}", "Net worth + total liabilities",
                            basis=Basis.STANDARD, unit="rupee", period=label, formula="net worth + total liabilities",
                            inputs=[net_worth[period], liabilities[period]],
                            compute=lambda equity_total, liabilities_total: equity_total + liabilities_total)
            book.check(f"fin.balance_sheet_balances@{label}",
                       f"Total assets equal net worth plus total liabilities ({label})", total, both,
                       tolerance=_tolerance(total, net_worth[period], liabilities[period]), severity="major",
                       note="a difference means a row was misread or the statement is misprinted")
    for period, net in change.items():
        label = period.label
        if period in cfo and period in cfi and period in cff:
            flows = book.add(f"fin.net_cash_flow@{label}", "Operating + investing + financing cash flows",
                             basis=Basis.STANDARD, unit="rupee", period=label,
                             formula="net cash from operating + investing + financing activities",
                             inputs=[cfo[period], cfi[period], cff[period]],
                             compute=lambda operating, investing, financing: operating + investing + financing)
            book.check(f"fin.cash_flows_add_up@{label}", f"The three cash flows add up to the change in cash ({label})",
                       net, flows, tolerance=_tolerance(net, cfo[period], cfi[period], cff[period]), severity="major",
                       note="a difference means a row was misread or the statement is misprinted")
        if period in opening and period in closing:
            computed = book.add(f"fin.closing_cash_computed@{label}", "Opening cash + net change in cash",
                                basis=Basis.STANDARD, unit="rupee", period=label,
                                formula="cash at the beginning of the period + net change in cash",
                                inputs=[opening[period], net],
                                compute=lambda opening_cash, movement: opening_cash + movement)
            book.check(f"fin.cash_reconciles@{label}", f"Opening cash plus the change equals closing cash ({label})",
                       closing[period], computed,
                       tolerance=_tolerance(closing[period], opening[period], net), severity="major",
                       note="a difference means a row was misread or the statement is misprinted")


def _enterprise_value(book: MetricBook, x: CalcInputs) -> None:
    """EV at the cap: post-issue market capitalisation plus the latest net debt, less the fresh issue's cash."""
    parsed = [(PeriodLabel.parse(mid.partition("@")[2]), mid) for mid in book.metrics
              if mid.startswith("fin.net_debt@") and book.metrics[mid].value is not None]
    debts = sorted((p, mid) for p, mid in parsed if p is not None)
    if not debts or "valuation.market_cap@cap" not in book.metrics:
        return
    period, debt_id = debts[-1]
    ev = book.add("valuation.ev@cap", "Enterprise value at the cap", basis=Basis.STANDARD, unit="rupee",
                  formula=f"market capitalisation at the cap + net debt ({period.label}) − fresh issue at the cap",
                  inputs=[book.q("valuation.market_cap@cap"), book.q(debt_id), book.q("issue.fresh_amount@cap")],
                  compute=lambda market_cap, net_debt, fresh_cash: market_cap + net_debt - fresh_cash,
                  note="net debt from the latest balance sheet; the fresh issue's proceeds are added to cash")
    latest = x.latest_fiscal_year("rhp.ebitda")
    if latest is not None and latest[1].value is not None and latest[1].value > 0:
        book.add("valuation.ev_ebitda@cap", "EV to EBITDA at the cap", basis=Basis.STANDARD, unit="multiple",
                 formula=f"enterprise value at the cap ÷ EBITDA ({latest[0].label})", inputs=[ev, latest[1]],
                 compute=lambda enterprise_value, year_ebitda: div(enterprise_value, year_ebitda, "EBITDA"))
