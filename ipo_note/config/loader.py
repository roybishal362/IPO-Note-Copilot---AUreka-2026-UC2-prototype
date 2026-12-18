"""Load and check a profile's configuration files.

The YAML reader is strict on purpose:

* numbers with a decimal point become ``Decimal`` (never binary floats);
* a key repeated in one mapping is an error (PyYAML would silently keep the last one);
* only ``true`` and ``false`` are booleans, so ``mode: off`` stays the text "off" (YAML 1.1 would read it as false).

Each file's SHA-256 is recorded. The policy checksum is what gate G0 shows and what a run compares against.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from functools import cache
from decimal import Decimal, InvalidOperation
from importlib import resources
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError

from ipo_note.config.models import AnchorRules, BankParams, ConfigError, FieldCatalogue, PolicyConfig, RunConfig
from ipo_note.reconcile.refmap import ReferenceMap
from ipo_note.settings import LLMMode, Profile, Settings


class StrictLoader(yaml.SafeLoader):
    """SafeLoader with Decimal floats, duplicate-key errors and true/false-only booleans."""


StrictLoader.yaml_implicit_resolvers = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:bool"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
StrictLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)


def _construct_decimal(loader: StrictLoader, node: yaml.ScalarNode) -> Decimal:
    text = str(loader.construct_scalar(node)).replace("_", "")
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ConfigError(f"line {node.start_mark.line + 1}: {text!r} is not a decimal number") from exc
    if not value.is_finite():
        raise ConfigError(f"line {node.start_mark.line + 1}: infinite or NaN values are not allowed")
    return value


def _construct_mapping(loader: StrictLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ConfigError(f"line {key_node.start_mark.line + 1}: key {key!r} appears twice")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


StrictLoader.add_constructor("tag:yaml.org,2002:float", _construct_decimal)
StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def read_yaml(path: Path) -> tuple[Any, str]:
    """Return the parsed document and the SHA-256 of the exact bytes read."""
    if not path.is_file():
        raise ConfigError(f"configuration file not found: {path}")
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{path.name} is not UTF-8 text") from exc
    try:
        data = yaml.load(text, Loader=StrictLoader)  # noqa: S506 - StrictLoader derives from SafeLoader
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name}: the top level must be a mapping")
    return data, hashlib.sha256(raw).hexdigest()


def _validate(model: type[BaseModel], data: Any, path: Path) -> Any:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        lines = []
        for err in exc.errors():
            where = ".".join(str(p) for p in err["loc"]) or "(top level)"
            lines.append(f"  {where}: {err['msg']}")
        raise ConfigError(f"{path.name} is invalid:\n" + "\n".join(lines)) from exc


@dataclass(frozen=True)
class LoadedFile:
    name: str
    path: Path
    sha256: str


@dataclass(frozen=True)
class ProfileConfig:
    profile: Profile
    directory: Path
    run: RunConfig
    policy: PolicyConfig
    bank: BankParams
    fields: FieldCatalogue
    files: dict[str, LoadedFile] = field(default_factory=dict)
    reference: ReferenceMap | None = None  # where the bank's own working, note and deck state each value (optional)
    anchor_rules: AnchorRules | None = None  # name rules for anchor investors the letter does not classify

    @property
    def policy_checksum(self) -> str:
        return self.files["policy"].sha256

    @property
    def fingerprint(self) -> str:
        """One hash over everything in the profile that can change a figure, recorded with each run.

        Every file counts whole except run.yaml, which counts by the settings that shape a result (the staleness
        limits, the profile). Its model settings (llm, budget, tracing, caching) never change a figure, so changing a
        model or a spend cap does not make an approved note look as if its figures had moved. Each model call is
        recorded in the audit trail with its model and tokens instead."""
        digest = hashlib.sha256()
        for name in sorted(self.files):
            sha = self._run_settings_sha() if name == "run" else self.files[name].sha256
            digest.update(f"{name}:{sha}\n".encode())
        return digest.hexdigest()

    def _run_settings_sha(self) -> str:
        shaping = self.run.model_dump(mode="json", exclude={"llm", "budget", "tracing", "cache_model_responses"})
        return hashlib.sha256(json.dumps(shaping, sort_keys=True).encode("utf-8")).hexdigest()

    def effective_llm_mode(self, settings: Settings) -> LLMMode:
        """Either switch set to off wins. run.yaml says whether this profile may use a model at all; the environment
        is the kill switch and picks the provider on this machine (bedrock for the bank, groq for the public demo)."""
        if settings.llm_mode is LLMMode.OFF or self.run.llm.mode is LLMMode.OFF:
            return LLMMode.OFF
        return settings.llm_mode


def load_profile(settings: Settings, directory: Path | None = None) -> ProfileConfig:
    folder = directory or settings.profile_dir
    files: dict[str, LoadedFile] = {}

    def load(name: str, model: type[BaseModel], path: Path) -> Any:
        data, sha = read_yaml(path)
        files[name] = LoadedFile(name=name, path=path, sha256=sha)
        return _validate(model, data, path)

    run: RunConfig = load("run", RunConfig, folder / "run.yaml")
    policy: PolicyConfig = load("policy", PolicyConfig, folder / "policy.yaml")
    bank: BankParams = load("bank_params", BankParams, folder / "bank_params.yaml")
    profile_fields = folder / "fields.yaml"
    if profile_fields.is_file():
        catalogue: FieldCatalogue = load("fields", FieldCatalogue, profile_fields)
    else:
        with resources.as_file(resources.files("ipo_note.config") / "fields.yaml") as packaged:
            catalogue = load("fields", FieldCatalogue, Path(packaged))
    profile_rules = folder / "anchor_origin.yaml"  # a profile may add to the packaged name rules
    if profile_rules.is_file():
        anchor_rules: AnchorRules = load("anchor_origin", AnchorRules, profile_rules)
    else:
        with resources.as_file(resources.files("ipo_note.config") / "anchor_origin.yaml") as packaged:
            anchor_rules = load("anchor_origin", AnchorRules, Path(packaged))
    reference_file = folder / "reference.yaml"  # written once per bank template, at onboarding
    reference: ReferenceMap | None = (load("reference", ReferenceMap, reference_file) if reference_file.is_file()
                                      else None)

    if run.profile is not settings.profile:
        raise ConfigError(f"run.yaml says profile '{run.profile.value}' but the active profile is '{settings.profile.value}'")
    expect_synthetic = settings.profile is Profile.DEMO
    for label, flag in (("policy.yaml", policy.policy.synthetic), ("bank_params.yaml", bank.synthetic)):
        if flag is not expect_synthetic:
            state = "synthetic: true" if expect_synthetic else "synthetic: false"
            raise ConfigError(f"{label} must say {state} in the {settings.profile.value} profile")
    if settings.profile is Profile.BANK:
        packaged_defaults = ("fields", "anchor_origin")  # these two may be the copies shipped inside the package
        for loaded in files.values():
            if loaded.name in packaged_defaults and loaded.path.parent != folder:
                continue
            settings.assert_safe_output(loaded.path)  # bank files may never sit inside the repository
    return ProfileConfig(
        profile=settings.profile,
        directory=folder,
        run=run,
        policy=policy,
        bank=bank,
        fields=catalogue,
        files=files,
        reference=reference,
        anchor_rules=anchor_rules,
    )


@cache
def default_anchor_rules() -> AnchorRules:
    """The packaged name rules, for a run that has no profile (tests, a quick check)."""
    with resources.as_file(resources.files("ipo_note.config") / "anchor_origin.yaml") as packaged:
        data, _ = read_yaml(Path(packaged))
    rules: AnchorRules = _validate(AnchorRules, data, Path("anchor_origin.yaml"))
    return rules
