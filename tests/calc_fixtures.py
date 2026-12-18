"""Synthetic inputs for calculation tests: a fictional issuer with round numbers that can be checked by hand.

Demo Optics: price band 190-200, lot 75, face value 10. Pre-issue 18,000,000 shares; fresh issue 2,000,000 and
offer for sale 4,000,000 (offer 6,000,000); employee reservation 50,000 at a 10 rupee discount. Net offer
5,950,000: QIB 50% (anchor 1,785,000 = 60%, QIB net 1,190,000), NIB 892,500 (595,000 + 297,500), retail 2,082,500.
"""

from __future__ import annotations

from decimal import Decimal

from ipo_note.calc.core import Q
from ipo_note.calc.inputs import CalcInputs, Peer

D = Decimal
CR = D(10) ** 7


def q(value, name: str = "input", unit: str | None = None, ref: str | None = None) -> Q:
    return Q(None if value is None else D(value), ref or f"test.{name.replace(' ', '_')}", name, unit)


def peer(name: str, pe, *, issuer: bool = False) -> Peer:
    return Peer(name=name, is_issuer=issuer, pe=q(pe, f"pe {name}", "multiple"), price=q(None, "price"),
                eps_diluted=q(None, "eps"), revenue=q(None, "revenue"))


def demo_inputs(**overrides) -> CalcInputs:
    periodic = {
        "rhp.revenue": {"FY2024": q(150 * CR), "FY2025": q(200 * CR), "FY2026": q(250 * CR), "3M to 2026-06-30": q(70 * CR)},
        "rhp.total_income": {"FY2024": q(155 * CR), "FY2025": q(205 * CR), "FY2026": q(260 * CR)},
        "rhp.pat": {"FY2024": q(20 * CR), "FY2025": q(30 * CR), "FY2026": q(40 * CR), "3M to 2026-06-30": q(-2 * CR)},
        "rhp.net_worth": {"FY2025": q(140 * CR), "FY2026": q(180 * CR)},
        "rhp.ebitda": {"FY2026": q(60 * CR)},
        "rhp.eps_diluted": {"FY2026": q("20.00"), "FY2025": q("15.00")},
        "rhp.nav_per_share": {"FY2026": q("100.00")},
        "rhp.pat_margin": {"FY2026": q("15.38")},
        "rhp.ronw": {"FY2026": q("25.00")},
    }
    base = dict(
        company="Demo Optics Limited",
        board="mainboard",
        price_floor=q(190, "price band floor"),
        price_cap=q(200, "price band cap"),
        employee_discount=q(10, "employee discount"),
        face_value=q(10, "face value"),
        lot_size=q(75, "lot"),
        fresh_shares=q(2_000_000, "fresh issue shares"),
        fresh_amount=q(None, "fresh issue amount"),
        ofs_shares=q(4_000_000, "offer for sale shares"),
        employee_shares=q(50_000, "employee reservation"),
        shareholder_shares=q(0, "shareholder reservation"),
        pre_issue_shares=q(18_000_000, "pre-issue shares"),
        post_issue_shares_stated=q(20_000_000, "post-issue shares stated"),
        qib_net_shares=q(1_190_000, "QIB net"),
        anchor_shares=q(1_785_000, "anchor"),
        anchor_price=q(200, "anchor price"),
        nib_shares=q(892_500, "NIB"),
        nib_big_shares=q(595_000, "NIB big"),
        nib_small_shares=q(297_500, "NIB small"),
        retail_shares=q(2_082_500, "retail"),
        net_offer_shares_stated=q(4_215_000, "net offer stated"),
        max_bid_qty_qib=q(4_164_975, "max QIB bid"),
        max_bid_value_qib=q(832_995_000, "max QIB bid value"),
        promoter_pre_shares=q(9_900_000, "promoter pre"),
        promoter_ofs_shares=q(1_800_000, "promoter OFS"),
        promoter_pre_pct_stated=q("55.00", "promoter pre pct"),
        periodic=periodic,
        peers=(peer("Our Company", None, issuer=True), peer("Peer A Limited", 30), peer("Peer B Limited", 20),
               peer("Peer C Limited", 10), peer("Peer D Limited", None)),
        industry_pe={"highest": q(30), "lowest": q(10), "average": q(20)},
    )
    base.update(overrides)
    return CalcInputs(**base)
