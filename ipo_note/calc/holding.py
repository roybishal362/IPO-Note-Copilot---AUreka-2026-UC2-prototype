"""Shareholding: promoter holding before and after the offer, public holding and free float.

Free float has four readings, all computed because the policy wording admits more than one
("at least 10% ... excluding promoters holding and lock-in shares"):
- template: shares offered ÷ pre-issue shares (the bank's working);
- offer ÷ post-issue shares (what the IC note's label says the working shows);
- tradable: (shares offered − anchor allocation, locked in after listing) ÷ post-issue shares;
- public holding: 100 − promoter and promoter-group holding after the offer.
"""

from __future__ import annotations

from ipo_note.calc.core import HUNDRED, MetricBook, div
from ipo_note.calc.inputs import CalcInputs
from ipo_note.calc.issue import POINTS
from ipo_note.records import Basis


def compute_holding(book: MetricBook, x: CalcInputs) -> None:
    book.add("holding.promoter_pre_pct", "Promoter and promoter-group holding before the offer", unit="percent",
             formula="promoter and promoter-group shares ÷ pre-issue shares × 100",
             inputs=[x.promoter_pre_shares, x.pre_issue_shares],
             compute=lambda p, n: div(p, n, "pre-issue shares") * HUNDRED)
    post_shares = book.add(
        "holding.promoter_post_shares", "Promoter and promoter-group shares after the offer", unit="shares",
        formula="shares before the offer − shares they sell in the offer for sale",
        inputs=[x.promoter_pre_shares, x.promoter_ofs_shares], compute=lambda pre, sold: pre - sold,
        note="assumes promoters do not subscribe in the offer",
    )
    for point in POINTS:
        post_total = book.q(f"issue.post_issue_shares@{point}")
        promoter_post = book.add(
            f"holding.promoter_post_pct@{point}", "Promoter and promoter-group holding after the offer", unit="percent",
            formula="promoter shares after the offer ÷ post-issue shares × 100", inputs=[post_shares, post_total],
            compute=lambda p, n: div(p, n, "post-issue shares") * HUNDRED,
        )
        book.add(f"holding.public_post_pct@{point}#standard", "Public holding after the offer (free float, public reading)",
                 basis=Basis.STANDARD, unit="percent", formula="100 − promoter holding after the offer",
                 inputs=[promoter_post], compute=lambda p: HUNDRED - p)
        book.add(f"holding.free_float_tradable@{point}#standard",
                 "Free float excluding promoters and locked-in anchor shares", basis=Basis.STANDARD, unit="percent",
                 formula="(shares offered − anchor allocation) ÷ post-issue shares × 100",
                 inputs=[book.q(f"issue.offer_shares@{point}"), x.anchor_shares, post_total],
                 compute=lambda offer, anchor, n: div(offer - anchor, n, "post-issue shares") * HUNDRED,
                 note="anchor shares are locked in after listing; pre-issue shareholders' remaining shares are "
                      "locked in or held by promoters")
        book.add(f"holding.offer_pct_post@{point}#standard", "Shares offered as a share of post-issue capital",
                 basis=Basis.STANDARD, unit="percent", formula="shares offered ÷ post-issue shares × 100",
                 inputs=[book.q(f"issue.offer_shares@{point}"), post_total],
                 compute=lambda offer, n: div(offer, n, "post-issue shares") * HUNDRED,
                 note="what the IC note's label describes ('of post issue capital'); the working divides by "
                      "pre-issue shares instead")
    book.add("holding.free_float#template", "Free float as computed by the working", basis=Basis.TEMPLATE,
             unit="percent", formula="shares offered ÷ pre-issue shares × 100",
             inputs=[book.q("issue.offer_shares@cap"), x.pre_issue_shares],
             compute=lambda offer, n: div(offer, n, "pre-issue shares") * HUNDRED,
             note="counts every offered share as floating, including the anchor shares under lock-in")
    if x.promoter_pre_shares.ok:
        book.add("holding.promoter_dilution_pct@cap", "Fall in promoter holding through the offer", unit="percent",
                 formula="promoter holding before − promoter holding after",
                 inputs=[book.q("holding.promoter_pre_pct"), book.q("holding.promoter_post_pct@cap")],
                 compute=lambda pre, post: pre - post)
