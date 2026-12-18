import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from ipo_note.config.loader import ConfigError, load_profile, read_yaml
from ipo_note.config.models import ModelRole
from ipo_note.settings import REPO_ROOT, LLMMode, Profile, SettingsError, load_settings

DEMO = REPO_ROOT / "profiles" / "demo"


def _settings(tmp_path: Path, **env):
    base = {"IPO_NOTE_PROFILE": "demo", "IPO_NOTE_LLM_MODE": "off"}
    base.update(env)
    return load_settings(base, dotenv_path=tmp_path / "absent.env")


def _copy_demo(tmp_path: Path) -> Path:
    target = tmp_path / "profile"
    shutil.copytree(DEMO, target)
    return target


# ------------------------------------------------------------------------------------------- settings


def test_private_root_inside_repo_is_refused(tmp_path):
    with pytest.raises(SettingsError, match="outside the repository"):
        _settings(tmp_path, IPO_NOTE_PRIVATE_ROOT=str(REPO_ROOT / "private"))


def test_bank_profile_needs_private_bank_folder(tmp_path):
    with pytest.raises(SettingsError):
        _settings(tmp_path, IPO_NOTE_PROFILE="bank")
    with pytest.raises(SettingsError, match="does not exist"):
        _settings(tmp_path, IPO_NOTE_PROFILE="bank", IPO_NOTE_PRIVATE_ROOT=str(tmp_path))


def test_bank_outputs_stay_private(tmp_path):
    (tmp_path / "bank").mkdir()
    settings = _settings(tmp_path, IPO_NOTE_PROFILE="bank", IPO_NOTE_PRIVATE_ROOT=str(tmp_path))
    assert settings.output_root.is_relative_to(tmp_path)
    with pytest.raises(SettingsError, match="inside the repository"):
        settings.assert_safe_output(REPO_ROOT / "samples" / "out.xlsx")


def test_unknown_values_are_rejected(tmp_path):
    with pytest.raises(SettingsError):
        _settings(tmp_path, IPO_NOTE_PROFILE="prod")
    with pytest.raises(SettingsError):
        _settings(tmp_path, IPO_NOTE_LLM_MODE="openai")


def test_dotenv_is_read_and_environment_wins(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text('# comment\nIPO_NOTE_LLM_MODE="bedrock"\nexport IPO_NOTE_AWS_REGION=ap-south-2\n', encoding="utf-8")
    settings = load_settings({"IPO_NOTE_LLM_MODE": "off"}, dotenv_path=dotenv)
    assert settings.llm_mode is LLMMode.OFF
    assert settings.aws_region == "ap-south-2"


# --------------------------------------------------------------------------------------------- config


def test_demo_profile_loads_with_checksums(tmp_path):
    settings = _settings(tmp_path)
    profile = load_profile(settings)
    assert profile.profile is Profile.DEMO
    assert set(profile.files) == {"run", "policy", "bank_params", "fields", "reference", "anchor_origin"}  # reference: optional
    assert profile.reference is not None
    assert len(profile.fingerprint) == 64
    assert profile.bank.net_worth == Decimal("12500.00") * Decimal(10) ** 7
    assert profile.run.llm.mode is LLMMode.GROQ  # the profile may use a model...
    assert profile.effective_llm_mode(settings) is LLMMode.OFF  # ...but nothing is called unless the environment says so
    assert profile.run.role(ModelRole.FIELD_AGENT) is None  # no model id until verified
    narrator = profile.run.role(ModelRole.NARRATOR)
    assert narrator is not None and narrator.model_id in profile.run.budget.prices
    assert {t.id for t in profile.policy.tests_for("mainboard")} >= {"MB-RATING", "MB-LIMITS", "MB-SAST"}


def test_the_packaged_anchor_name_rules_come_with_every_profile(tmp_path):
    profile = load_profile(_settings(tmp_path))
    rules = profile.anchor_rules
    assert rules is not None and {"PTE", "LLC"} <= set(rules.foreign_forms) and "SINGAPORE" in rules.foreign_places
    assert "ALTERNATIVE INVESTMENT FUND" in rules.aif_phrases and len(rules.foreign_institutions) > 20
    assert profile.files["anchor_origin"].path.name == "anchor_origin.yaml" and len(profile.files["anchor_origin"].sha256) == 64


def test_a_profile_can_carry_its_own_anchor_rules_and_the_run_fingerprint_follows(tmp_path):
    packaged = load_profile(_settings(tmp_path))
    folder = _copy_demo(tmp_path)
    (folder / "anchor_origin.yaml").write_text("foreign_forms:\n  - ZZZ\nforeign_places:\n  - HONG KONG\n", encoding="utf-8")
    own = load_profile(_settings(tmp_path), folder)
    assert own.anchor_rules.foreign_forms == ("ZZZ",) and own.anchor_rules.foreign_places == ("HONG KONG",)
    assert own.anchor_rules.aif_phrases == ()  # a profile's file replaces the packaged lists; it does not merge
    assert own.files["anchor_origin"].path.parent == folder
    assert own.fingerprint != packaged.fingerprint  # a changed rule is a different run


@pytest.mark.parametrize(("text", "message"), [
    ("foreign_forms:\n  - pte\n", "upper case"),
    ("foreign_forms:\n  - L.L.C.\n", "no punctuation"),
    ("foreign_forms:\n  - PTE  LTD\n", "single spaces"),
    ("foreign_forms:\n  - PTE\n  - PTE\n", "listed twice"),
    ("foreign_form:\n  - PTE\n", "Extra inputs"),
    ("foreign_forms: PTE\n", "valid"),
])
def test_anchor_name_rules_that_could_never_match_are_refused(tmp_path, text, message):
    folder = _copy_demo(tmp_path)
    (folder / "anchor_origin.yaml").write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError) as err:
        load_profile(_settings(tmp_path), folder)
    assert message in str(err.value)


def test_kill_switch_wins_over_run_yaml(tmp_path):
    folder = _copy_demo(tmp_path)
    text = (folder / "run.yaml").read_text(encoding="utf-8").replace('mode: "off"', "mode: bedrock")
    (folder / "run.yaml").write_text(text, encoding="utf-8")
    off = _settings(tmp_path, IPO_NOTE_LLM_MODE="off")
    on = _settings(tmp_path, IPO_NOTE_LLM_MODE="bedrock")
    assert load_profile(off, folder).effective_llm_mode(off) is LLMMode.OFF
    assert load_profile(on, folder).effective_llm_mode(on) is LLMMode.BEDROCK


def test_strict_yaml_rules(tmp_path):
    path = tmp_path / "x.yaml"
    path.write_text("a: 1\na: 2\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="appears twice"):
        read_yaml(path)
    path.write_text("mode: off\nflag: yes\nrate: 0.1\nok: true\n", encoding="utf-8")
    data, sha = read_yaml(path)
    assert data == {"mode": "off", "flag": "yes", "rate": Decimal("0.1"), "ok": True}
    assert isinstance(data["rate"], Decimal) and len(sha) == 64
    path.write_text("value: .nan\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        read_yaml(path)


def _edit(folder: Path, name: str, old: str, new: str) -> None:
    path = folder / name
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{old!r} not in {name}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


@pytest.mark.parametrize(
    ("name", "old", "new", "message"),
    [
        ("run.yaml", "allowed_classes: [public]\n      max_tokens: 1024", "allowed_classes: [public, restricted]\n      max_tokens: 1024", "never be sent"),
        ("run.yaml", "allowed_classes: [public]\n      max_tokens: 1024", "allowed_classes: [public, internal]\n      max_tokens: 1024", "written approval"),
        ("run.yaml", "langsmith: false", "langsmith: true\n  hide_inputs: false", "hide_inputs"),
        ("run.yaml", "daily_usd_cap: 4.00", "daily_usd_cap: 40.00", "cannot exceed"),
        ("run.yaml", "profile: demo", "profile: bank", "active profile"),
        ("bank_params.yaml", "synthetic: true", "synthetic: false", "synthetic: true"),
        ("bank_params.yaml", "net_worth: 12500.00", "net_worth: -5", "greater than 0"),
        ("bank_params.yaml", "net_worth: 12500.00", "net_worth: 12500.00\nnet_wroth: 1", "Extra inputs"),
        ("bank_params.yaml", "mainboard_ipo_outstanding: 1240.00", "mainboard_ipo_outstanding: 10.00", "more than the stated"),
        ("policy.yaml", "limit_ids: [L-INT-SINGLE,", "limit_ids: [L-NOT-THERE,", "unknown limits"),
        ("policy.yaml", "limit_ids: [L-INT-SME,", "limit_ids: [L-INT-SINGLE,", "do not apply to sme"),
        ("policy.yaml", 'min_rating: "A-"', 'min_rating: "AA++"', "pattern"),
        ("policy.yaml", "kind: rating_min", "kind: rating_minimum", "does not match any of the expected tags"),
    ],
)
def test_invalid_profiles_fail_loudly(tmp_path, name, old, new, message):
    folder = _copy_demo(tmp_path)
    _edit(folder, name, old, new)
    with pytest.raises(ConfigError) as err:
        load_profile(_settings(tmp_path), folder)
    assert message in str(err.value)


def test_policy_without_version_still_loads_and_is_flagged_for_g0(tmp_path):
    folder = _copy_demo(tmp_path)
    _edit(folder, "policy.yaml", "version: DEMO-2026.1", "version: null")
    _edit(folder, "policy.yaml", "effective_date: 2026-04-01", "effective_date: null")
    profile = load_profile(_settings(tmp_path), folder)
    assert profile.policy.policy.version is None and profile.policy.policy.effective_date is None


def test_model_settings_never_move_the_run_fingerprint_but_result_settings_do(tmp_path):
    folder = _copy_demo(tmp_path)
    base = load_profile(_settings(tmp_path), folder).fingerprint
    run = folder / "run.yaml"
    text = run.read_text(encoding="utf-8")
    run.write_text(text.replace("daily_usd_cap: 4.00", "daily_usd_cap: 2.00").replace("max_tokens: 1500", "max_tokens: 1400"),
                   encoding="utf-8")
    assert load_profile(_settings(tmp_path), folder).fingerprint == base  # a spend cap or token limit changes no figure
    run.write_text(text.replace("staleness_days_bank_params: 95", "staleness_days_bank_params: 60"), encoding="utf-8")
    assert load_profile(_settings(tmp_path), folder).fingerprint != base  # a staleness limit can
