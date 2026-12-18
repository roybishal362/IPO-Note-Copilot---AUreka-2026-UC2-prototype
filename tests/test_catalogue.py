"""Every field an extractor emits is registered in the packaged catalogue, so review rules apply to it."""

from pathlib import Path

from ipo_note.config.loader import read_yaml
from ipo_note.config.models import FieldCatalogue
from ipo_note.extract.anchor import extract_anchor_letter
from ipo_note.extract.base import TextIndex
from ipo_note.extract.nse import extract_issue_information, extract_security_parameters
from ipo_note.extract.rhp import extract_rhp
from fixtures_rhp import demo_rhp_pages
from fixtures_text import ANCHOR_PAGES, NSE_ISSUE_PAGES, NSE_PARAMS_PAGES
from helpers import pdftext

CATALOGUE = FieldCatalogue.model_validate(read_yaml(Path(__file__).parents[1] / "ipo_note" / "config" / "fields.yaml")[0])


def emitted_ids() -> set[str]:
    ids = set()
    for extract, pages in ((extract_issue_information, NSE_ISSUE_PAGES), (extract_security_parameters, NSE_PARAMS_PAGES)):
        ids |= {r.field_id for r in extract(TextIndex.build("x", pdftext(*pages))).records.values()}
    ids |= {r.field_id for r in extract_anchor_letter(TextIndex.build("x", pdftext(*ANCHOR_PAGES))).result.records.values()}
    ids |= {r.field_id for r in extract_rhp(TextIndex.build("x", pdftext(*demo_rhp_pages()), drop_boilerplate=False)).records.values()}
    return ids


def test_every_emitted_field_is_catalogued():
    unknown = sorted(i for i in emitted_ids() if CATALOGUE.spec_for(i) is None)
    assert unknown == []


def test_table_columns_resolve_to_their_table():
    assert CATALOGUE.spec_for("rhp.peers.pe").id == "rhp.peers"
    assert CATALOGUE.spec_for("rhp.litigation.tax").id == "rhp.litigation"
    assert CATALOGUE.spec_for("rhp.pat.extra") is None  # only table fields have columns


def test_critical_fields_are_mandatory_and_unique():
    ids = [f.id for f in CATALOGUE.fields]
    assert len(ids) == len(set(ids))
    assert all(f.mandatory for f in CATALOGUE.fields if f.critical)
