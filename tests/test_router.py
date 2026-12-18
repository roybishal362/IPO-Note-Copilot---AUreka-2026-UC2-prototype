import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from ipo_note.config.loader import load_profile
from ipo_note.config.models import ModelRole
from ipo_note.guard.router import ModelCallRefused, ModelGateway, ModelInput, SpendEntry, SpendMeter, bank_value_canaries
from ipo_note.records import BuildClass, now_ist
from ipo_note.settings import REPO_ROOT, load_settings

MODEL = "demo.model-id-v1"
PUBLIC = ModelInput("RHP-demo", BuildClass.PUBLIC, "Revenue from operations was Rs 1,000 million.")
DEMO_CANARY = "Demo Secret Holdings"


def _profile(tmp_path: Path, *, mode: str = "bedrock", run_cap: int = 90, role_cap: int = 40, daily: str = "4.00", stop: str = "15.00"):
    folder = tmp_path / "profile"
    shutil.copytree(REPO_ROOT / "profiles" / "demo", folder)
    run = (folder / "run.yaml").read_text(encoding="utf-8")
    run = run.replace('mode: "off"', f"mode: {mode}")
    run = run.replace("    field_agent:\n      model_id: null", f"    field_agent:\n      model_id: {MODEL}")
    run = run.replace("max_calls_per_run: 40", f"max_calls_per_run: {role_cap}")
    run = run.replace("max_calls_per_run: 90", f"max_calls_per_run: {run_cap}")
    run = run.replace("daily_usd_cap: 4.00", f"daily_usd_cap: {daily}").replace("hard_stop_usd: 15.00", f"hard_stop_usd: {stop}")
    run = run.replace(
        "  prices:\n",
        f"  prices:\n    {MODEL}: {{input_per_million_usd: 2.00, output_per_million_usd: 10.00, source: test fixture}}\n",
    )
    (folder / "run.yaml").write_text(run, encoding="utf-8")
    settings = load_settings({"IPO_NOTE_PROFILE": "demo", "IPO_NOTE_LLM_MODE": "bedrock"}, dotenv_path=tmp_path / "none")
    return load_profile(settings, folder), settings


def _gateway(tmp_path, **kwargs):
    profile, settings = _profile(tmp_path, **kwargs)
    return ModelGateway(profile, settings, SpendMeter(tmp_path / "spend.jsonl"), run_id="run-1", extra_canaries=[DEMO_CANARY])


def _refused(gateway, role, inputs, code, instructions=""):
    with pytest.raises(ModelCallRefused) as err:
        gateway.approve(role, inputs, instructions=instructions)
    assert err.value.code == code, err.value


def test_public_input_is_allowed_and_metered(tmp_path):
    gateway = _gateway(tmp_path)
    approval = gateway.approve(ModelRole.FIELD_AGENT, [PUBLIC], instructions="Find the lot size.")
    assert approval.model_id == MODEL and approval.max_tokens == 1024
    entry = gateway.record(approval, input_tokens=1_000_000, output_tokens=100_000)
    assert Decimal(entry.usd) == Decimal("3.000000")  # 1M x $2 + 0.1M x $10
    assert gateway.meter.totals(run_id="run-1")["calls"] == 1


def test_kill_switch(tmp_path):
    profile, _ = _profile(tmp_path)
    off = load_settings({"IPO_NOTE_PROFILE": "demo", "IPO_NOTE_LLM_MODE": "off"}, dotenv_path=tmp_path / "none")
    gateway = ModelGateway(profile, off, SpendMeter(tmp_path / "s.jsonl"), run_id="r")
    _refused(gateway, ModelRole.FIELD_AGENT, [PUBLIC], "llm_off")


def test_unconfigured_role_and_missing_price(tmp_path):
    gateway = _gateway(tmp_path)
    _refused(gateway, ModelRole.VISION_READER, [PUBLIC], "role_not_configured")
    _refused(gateway, ModelRole.FIELD_AGENT, [], "no_inputs")


@pytest.mark.parametrize("cls", [BuildClass.INTERNAL, BuildClass.RESTRICTED, BuildClass.LICENSED, BuildClass.GOVERNANCE, BuildClass.UNKNOWN])
def test_non_public_inputs_never_reach_a_model(tmp_path, cls):
    gateway = _gateway(tmp_path)
    _refused(gateway, ModelRole.FIELD_AGENT, [PUBLIC, ModelInput("DOC-x", cls, "harmless text")], "class_not_allowed")


def test_canary_values_in_prompt_are_blocked(tmp_path):
    gateway = _gateway(tmp_path)
    leaky = ModelInput("RHP-demo", BuildClass.PUBLIC, f"Holding in {DEMO_CANARY.upper()} is noted.")
    _refused(gateway, ModelRole.FIELD_AGENT, [leaky], "canary_in_prompt")
    _refused(gateway, ModelRole.FIELD_AGENT, [PUBLIC], "canary_in_prompt", instructions="Net worth is 12,500.00 crore")


def test_bank_value_canaries_cover_profile_figures(tmp_path):
    profile, _ = _profile(tmp_path)
    canaries = bank_value_canaries(profile)
    assert "12,500.00" in canaries and "12500.00" in canaries and "14,400.00" in canaries
    assert all(len(c) >= 7 for c in canaries)


def test_run_and_role_call_caps(tmp_path):
    gateway = _gateway(tmp_path, run_cap=2, role_cap=5)
    for _ in range(2):
        gateway.record(gateway.approve(ModelRole.FIELD_AGENT, [PUBLIC]), 10, 10)
    _refused(gateway, ModelRole.FIELD_AGENT, [PUBLIC], "run_call_cap")
    role_limited = _gateway(tmp_path / "b", run_cap=50, role_cap=1)
    role_limited.record(role_limited.approve(ModelRole.FIELD_AGENT, [PUBLIC]), 10, 10)
    _refused(role_limited, ModelRole.FIELD_AGENT, [PUBLIC], "role_call_cap")


def test_daily_cap_and_hard_stop_survive_restarts(tmp_path):
    gateway = _gateway(tmp_path, daily="1.00", stop="15.00")
    gateway.record(gateway.approve(ModelRole.FIELD_AGENT, [PUBLIC]), 500_000, 0)  # $1.00
    fresh = ModelGateway(gateway.profile, gateway.settings, SpendMeter(tmp_path / "spend.jsonl"), run_id="run-2")
    _refused(fresh, ModelRole.FIELD_AGENT, [PUBLIC], "daily_cap")

    stop = _gateway(tmp_path / "c", daily="5.00", stop="5.00")
    stop.meter.append(SpendEntry(at="2026-01-01T10:00:00+05:30", run_id="old", role="field_agent", model_id=MODEL,
                                 input_tokens=0, output_tokens=0, usd="5.000000"))
    _refused(stop, ModelRole.FIELD_AGENT, [PUBLIC], "hard_stop")


def test_negative_tokens_are_rejected(tmp_path):
    gateway = _gateway(tmp_path)
    approval = gateway.approve(ModelRole.FIELD_AGENT, [PUBLIC])
    with pytest.raises(ValueError):
        gateway.record(approval, -1, 0)


def test_spend_log_is_append_only_jsonl(tmp_path):
    gateway = _gateway(tmp_path)
    gateway.record(gateway.approve(ModelRole.FIELD_AGENT, [PUBLIC]), 100, 50)
    lines = (tmp_path / "spend.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and '"run_id": "run-1"' in lines[0]
    assert lines[0].count(now_ist().date().isoformat()) == 1
