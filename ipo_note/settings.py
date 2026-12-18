"""Runtime settings: profile switch, private data root and path safety.

One code path serves two profiles:

* ``demo``: synthetic bank parameters. Safe for the public repository, the deck and the video.
* ``bank``: real bank parameters, read only from a private root that lives outside the repository.

Settings come from environment variables, optionally seeded from a local ``.env`` file that is never
committed. Environment variables always win over ``.env``.
"""

from __future__ import annotations

import os
from enum import Enum
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

REPO_ROOT = Path(__file__).resolve().parent.parent

PRIVATE_SUBDIRS = ("pack", "bank", "answer_keys", "runs", "cache", "logs", "canary")


class SettingsError(RuntimeError):
    """Raised when the configuration is unsafe or incomplete."""


class Profile(str, Enum):
    DEMO = "demo"
    BANK = "bank"


class LLMMode(str, Enum):
    OFF = "off"
    BEDROCK = "bedrock"
    GROQ = "groq"


def _read_dotenv(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines. Comments and blank lines are ignored; surrounding quotes are removed."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key] = value
    return values


def is_within(path: Path, root: Path) -> bool:
    """True if ``path`` is ``root`` or lies inside it (after resolving symlinks and ``..``)."""
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile: Profile = Profile.DEMO
    private_root: Path | None = None
    llm_mode: LLMMode = LLMMode.OFF
    ai_risks: bool = False
    ai_second_reader: bool = False
    aws_profile: str = "aureka"
    aws_region: str = "ap-south-1"
    repo_root: Path = REPO_ROOT
    ledger_key: str | None = Field(default=None, repr=False)  # the audit trail's signing key; never printed
    groq_api_key: str | None = Field(default=None, repr=False)  # read from GROQ_API_KEY; never printed or logged

    def validate_safety(self) -> None:
        if self.private_root is not None:
            if is_within(self.private_root, self.repo_root):
                raise SettingsError(
                    "The private root must live outside the repository, so private files can never be committed."
                )
        if self.profile is Profile.BANK:
            root = self.require_private_root()
            if not (root / "bank").is_dir():
                raise SettingsError(f"Bank profile selected, but {root / 'bank'} does not exist.")

    def require_private_root(self) -> Path:
        if self.private_root is None:
            raise SettingsError("IPO_NOTE_PRIVATE_ROOT is not set. It is required for this action.")
        if not self.private_root.is_dir():
            raise SettingsError(f"Private root {self.private_root} does not exist.")
        return self.private_root

    @property
    def profile_dir(self) -> Path:
        if self.profile is Profile.DEMO:
            return self.repo_root / "profiles" / "demo"
        return self.require_private_root() / "bank"

    def private_dir(self, name: str) -> Path:
        if name not in PRIVATE_SUBDIRS:
            raise SettingsError(f"Unknown private folder {name!r}.")
        path = self.require_private_root() / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def output_root(self) -> Path:
        """Where run outputs go. Bank-profile outputs always go to the private root."""
        if self.profile is Profile.BANK:
            return self.private_dir("runs") / "bank"
        if self.private_root is not None:
            return self.private_dir("runs") / "demo"
        local = self.repo_root / "runs" / "demo"  # ignored by git
        local.mkdir(parents=True, exist_ok=True)
        return local

    @property
    def ledger_dir(self) -> Path:
        """The audit trail and its anchor. Bank-profile trails live in the private root, outside the repository."""
        base = self.private_dir("logs") if self.private_root is not None else self.repo_root / "logs"  # logs/ is ignored
        path = base / self.profile.value / "audit"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def cache_root(self) -> Path:
        """Document text and model responses contain document content, so they stay private."""
        if self.private_root is not None:
            return self.private_dir("cache")
        local = self.repo_root / "cache"  # ignored by git
        local.mkdir(parents=True, exist_ok=True)
        return local

    def assert_safe_output(self, path: Path) -> None:
        """Bank-profile artefacts may never be written inside the repository."""
        if self.profile is Profile.BANK and is_within(path, self.repo_root):
            raise SettingsError(f"Refusing to write bank-profile output inside the repository: {path}")


def load_settings(env: dict[str, str] | None = None, *, dotenv_path: Path | None = None) -> Settings:
    file_values = _read_dotenv(dotenv_path or (REPO_ROOT / ".env"))
    merged = {**file_values, **(env if env is not None else dict(os.environ))}

    def pick(key: str) -> str | None:
        value = merged.get(key)
        return value if value not in (None, "") else None

    def pick_or(key: str, default: str) -> str:
        return pick(key) or default

    try:
        profile = Profile(pick_or("IPO_NOTE_PROFILE", "demo").lower())
        llm_mode = LLMMode(pick_or("IPO_NOTE_LLM_MODE", "off").lower())
    except ValueError as exc:
        raise SettingsError(str(exc)) from exc
    root = pick("IPO_NOTE_PRIVATE_ROOT")
    ledger_key = pick("IPO_NOTE_LEDGER_KEY")
    if ledger_key is not None and len(ledger_key) < 32:
        raise SettingsError("IPO_NOTE_LEDGER_KEY is too short: use at least 32 random characters "
                            "(for example 64 hexadecimal digits)")
    settings = Settings(
        profile=profile,
        private_root=Path(root).expanduser() if root else None,
        llm_mode=llm_mode,
        ai_risks=pick_or("IPO_NOTE_AI_RISKS", "off").lower() in {"on", "true", "1", "yes"},
        ai_second_reader=pick_or("IPO_NOTE_AI_SECOND_READER", "off").lower() in {"on", "true", "1", "yes"},
        aws_profile=pick_or("IPO_NOTE_AWS_PROFILE", "aureka"),
        aws_region=pick_or("IPO_NOTE_AWS_REGION", "ap-south-1"),
        ledger_key=ledger_key,
        groq_api_key=pick("GROQ_API_KEY"),
    )
    settings.validate_safety()
    return settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()
