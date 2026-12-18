"""The narrate step inside a run: a checked draft reaches the note and the trail; a refused one leaves only words.

The narrator is a stub here (no provider is called); ipo_note.llm.narrate's own checks are tested in test_narrate.py.
"""

from __future__ import annotations

from pathlib import Path

from docx import Document
from graph_fixtures import build_rig, complete, entries, settle, to_g1

from ipo_note.audit.ledger import AuditAction
from ipo_note.llm.narrate import NarrateOutcome
from ipo_note.llm.types import Narrative

DRAFT = Narrative("Demo Optics Limited is offering its shares through a book-built issue on the main board.",
                  "openai/gpt-oss-120b", "a" * 64, 0, "2026-12-18T10:00:00+05:30")


def _through_g1(tmp_path: Path, outcome: NarrateOutcome):
    rig = build_rig(tmp_path)
    asked: list[object] = []

    def narrator(result, run_id, previous):
        asked.append(previous)
        return outcome

    rig.rt._narrator = narrator
    st = complete(rig, settle(rig, to_g1(rig)))
    return rig, st, asked


def _note_text(folder: Path) -> str:
    return "\n".join(cell.text for path in folder.glob("*.docx") for table in Document(str(path)).tables
                     for row in table.rows for cell in row.cells)


def test_a_checked_draft_reaches_the_note_and_the_call_is_on_the_trail(tmp_path):
    rig, st, asked = _through_g1(tmp_path, NarrateOutcome(DRAFT, "drafted", "drafted from public facts",
                                                          "openai/gpt-oss-120b", 900, 120))
    assert st.gate == "G2" and asked == [None]
    assert rig.values()["narrative"]["text"] == DRAFT.text
    calls = entries(rig, AuditAction.MODEL_CALL)
    assert len(calls) == 1 and calls[0].subject == "narrator" and calls[0].actor == "system"
    assert calls[0].detail["status"] == "drafted" and calls[0].detail["input_tokens"] == 900
    text = _note_text(rig.rt.version_dir(st.run_id, 1))
    assert DRAFT.text in text and "Drafted by openai/gpt-oss-120b" in text


def test_a_refused_call_leaves_the_note_in_the_issuers_words_and_nothing_on_the_trail(tmp_path):
    rig, st, _ = _through_g1(tmp_path, NarrateOutcome(None, "refused", "LLM-off mode is active (kill switch)"))
    assert st.gate == "G2" and rig.values()["narrative"] is None
    assert entries(rig, AuditAction.MODEL_CALL) == []
    assert "In brief" not in _note_text(rig.rt.version_dir(st.run_id, 1))


def test_a_rejected_draft_is_on_the_trail_with_the_figures_that_were_not_in_the_facts(tmp_path):
    rejected = NarrateOutcome(None, "rejected", "1 figure(s) are not in the facts", "openai/gpt-oss-120b", 800, 90,
                              unsupported=("1300",))
    rig, st, _ = _through_g1(tmp_path, rejected)
    call = entries(rig, AuditAction.MODEL_CALL)[0]
    assert call.detail["status"] == "rejected" and call.detail["unsupported_figures"] == "1300"
    assert "In brief" not in _note_text(rig.rt.version_dir(st.run_id, 1))
