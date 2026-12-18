"""Stop-loss, the grey-market indicator and the bid economics.

The grey-market premium is an unregulated indicator: it is used only when the reviewer enters it with its source
and time, and every metric built on it says so (Data Document 4.3).

Bid economics (the working's "IPO working" sheet, repaired): the application money is funded through TREPS;
most of it is placed in deposits while it is blocked and the rest stays in a current account. The gain is the
expected listing premium on the allotted shares. Every rate and day count is a reviewer input; the working's
own constants (95% placed, 2 current-account days) are offered as defaults, marked assumed.
"""

from __future__ import annotations

from decimal import Decimal

from ipo_note.calc.core import DAYS_IN_YEAR, HUNDRED, MetricBook, Q, div, plain
from ipo_note.calc.inputs import ReviewerInputs, TemplateConventions
from ipo_note.records import Basis

GMP_CAVEAT = "grey-market premium: unregulated indicator entered by the reviewer; not relied on for compliance"


def compute_market(book: MetricBook, r: ReviewerInputs, tc: TemplateConventions, price: Q, stop_loss_pct: Q | None) -> None:
    if stop_loss_pct is not None:
        loss = book.add("market.stop_loss_amount", "Stop-loss per share", unit="rupee_per_share",
                        formula="stop-loss percentage × acquisition price", inputs=[stop_loss_pct, price],
                        compute=lambda p, px: p / HUNDRED * px, note="acquisition price taken as the bid price")
        book.add("market.stop_loss_trigger", "Stop-loss trigger price", unit="rupee_per_share",
                 formula="acquisition price − stop-loss per share", inputs=[price, loss], compute=lambda px, l: px - l)

    gmp = r.q("gmp", "grey-market premium per share", "rupee_per_share")
    gmp = Q(gmp.value, gmp.ref, gmp.name, gmp.unit, note=gmp.note if not gmp.ok else (r.gmp_source or "source not given"))
    book.add("market.gmp_pct", "Grey-market premium as a share of the price", unit="percent",
             formula="grey-market premium ÷ bid price × 100", inputs=[gmp, price],
             compute=lambda g, p: div(g, p, "bid price") * HUNDRED, note=GMP_CAVEAT)
    book.add("market.expected_listing_price", "Expected listing price (indicator)", unit="rupee_per_share",
             formula="bid price + grey-market premium", inputs=[price, gmp], compute=lambda p, g: p + g, note=GMP_CAVEAT)

    amount = book.q("allotment.application_amount#standard", "application amount")
    days = r.q("days_blocked", "days the application money is blocked", "days")
    treps = r.q("treps_rate_pct", "TREPS borrowing rate", "percent")
    fd = r.q("fd_rate_pct", "deposit rate on the placed portion", "percent")
    placed = (r.q("fd_placement_pct", "share placed in deposits", "percent") if r.fd_placement_pct is not None
              else tc.q("fd_placement_pct", "share placed in deposits", "percent"))
    fd_cost = book.add(
        "economics.deposit_carry_cost", "Carry cost on the placed portion", basis=Basis.STANDARD, unit="rupee",
        formula="application × share placed × (TREPS rate − deposit rate) × days ÷ 365",
        inputs=[amount, placed, treps, fd, days],
        compute=lambda a, f, t, d, n: a * f / HUNDRED * (t - d) / HUNDRED * n / DAYS_IN_YEAR,
    )
    ca_cost = book.add(
        "economics.current_account_cost", "Funding cost on the current-account portion", basis=Basis.STANDARD,
        unit="rupee", formula="application × (1 − share placed) × TREPS rate × days ÷ 365",
        inputs=[amount, placed, treps, days],
        compute=lambda a, f, t, n: a * (HUNDRED - f) / HUNDRED * t / HUNDRED * n / DAYS_IN_YEAR,
        note="the working uses a fixed 2 days here whatever the days blocked",
    )
    total_cost = book.add("economics.funding_cost", "Total funding cost of the application", basis=Basis.STANDARD,
                          unit="rupee", formula="carry cost on the placed portion + current-account cost",
                          inputs=[fd_cost, ca_cost], compute=lambda a, b: a + b)
    for s in r.scenarios:
        tag = f"{plain(s)}x"
        shares = book.q(f"allotment.shares@{tag}#standard")
        gain = book.add(f"economics.listing_gain@{tag}", f"Expected listing gain at {tag}", basis=Basis.STANDARD,
                        unit="rupee", formula="allotted shares × grey-market premium", inputs=[shares, gmp],
                        compute=lambda n, g: n * g, note=GMP_CAVEAT)
        net = book.add(f"economics.net_gain@{tag}", f"Expected gain net of funding cost at {tag}", basis=Basis.STANDARD,
                       unit="rupee", formula="expected listing gain − total funding cost", inputs=[gain, total_cost],
                       compute=lambda g, c: g - c, note=GMP_CAVEAT)
        book.add(f"economics.annualised_return@{tag}", f"Annualised return on the blocked money at {tag}",
                 basis=Basis.STANDARD, unit="percent",
                 formula="net gain ÷ (application × days ÷ 365) × 100", inputs=[net, amount, days],
                 compute=lambda g, a, n: div(g, a * n / DAYS_IN_YEAR, "application × days") * HUNDRED,
                 note=GMP_CAVEAT)


def stop_loss_input(pct: Decimal | None, ref: str) -> Q | None:
    return None if pct is None else Q(pct, ref, "stop-loss percentage", "percent")
