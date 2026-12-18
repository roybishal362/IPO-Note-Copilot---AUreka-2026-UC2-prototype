"""Start the API on this machine: `ipo-note serve`.

It listens on the loopback address only. The prototype is a single-desk tool on the analyst's own computer; serving
it to a network would need the bank's TLS, single sign-on and hosting, which are out of this build's scope and are
named as such in the deployment notes.
"""

from __future__ import annotations

import ipaddress
from pathlib import Path

from fastapi import FastAPI

from ipo_note.api.app import create_app
from ipo_note.api.users import Directory
from ipo_note.config.loader import load_profile
from ipo_note.graph.engine import RunEngine
from ipo_note.graph.runtime import Runtime
from ipo_note.settings import Profile, Settings, SettingsError


def users_file(settings: Settings) -> Path:
    return settings.profile_dir / "users.yaml"


def packs_root(settings: Settings) -> Path:
    """Where the packs a run can be started on live: the synthetic samples, or the bank's folder in the private root."""
    if settings.profile is Profile.BANK:
        return settings.require_private_root() / "pack"
    return settings.repo_root / "samples" / "packs"


def build_app(settings: Settings, *, office: bool = True, origins: tuple[str, ...] | None = None) -> FastAPI:
    profile = load_profile(settings)
    directory = Directory.load(users_file(settings), passwords_required=settings.profile is Profile.BANK)
    engine = RunEngine(Runtime(settings, profile, office=office))
    if origins:
        return create_app(engine, directory, packs_root=packs_root(settings), origins=origins)
    return create_app(engine, directory, packs_root=packs_root(settings))


def check_host(host: str) -> str:
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        raise SettingsError(f"{host} is not this machine. The prototype serves 127.0.0.1 only; a network deployment "
                            "needs the bank's TLS and single sign-on in front of it.")
    return host
