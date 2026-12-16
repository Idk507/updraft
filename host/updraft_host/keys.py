"""The NVIDIA API key: kept in Windows Credential Manager, handed only to the engine process (INV-9).

Credential Manager is Windows' own password store (Control Panel > Credential Manager). What is saved there is
encrypted for the signed-in Windows user. ``keyring`` is a thin wrapper over its CredRead / CredWrite calls.

A key in the ``NVIDIA_API_KEY`` environment variable still works, for development. It is taken out of this
process's environment at startup, so that the guard and anything else the host starts never inherit it.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from enum import Enum
from typing import Any

ENV_NAME = "NVIDIA_API_KEY"
SERVICE_ENV = "UPDRAFT_KEY_SERVICE"  # tests point this at a throwaway entry, never the user's own
ACCOUNT = "nvidia-api-key"

_from_env = ""


class Source(Enum):
    NONE = "none"
    SAVED = "saved"
    ENVIRONMENT = "environment"


class KeyStoreError(RuntimeError):
    """Credential Manager refused. The message never contains the key."""


def _service() -> str:
    return os.environ.get(SERVICE_ENV) or "Updraft"


def _store() -> Any:
    # Named explicitly: keyring's automatic backend discovery does not survive being frozen into an .exe.
    from keyring.backends.Windows import WinVaultKeyring

    return WinVaultKeyring()  # type: ignore[no-untyped-call]


def usable(key: str) -> bool:
    """Whether this could be an API key at all. It goes in an HTTP header: printable ASCII, no spaces."""
    return 8 <= len(key) <= 512 and all(33 <= ord(c) <= 126 for c in key)


def saved() -> str:
    try:
        return str(_store().get_password(_service(), ACCOUNT) or "")
    except Exception as exc:
        raise KeyStoreError(f"Windows Credential Manager could not be read ({type(exc).__name__})") from None


def save(key: str) -> None:
    if not usable(key):
        raise KeyStoreError("that does not look like an API key")
    try:
        _store().set_password(_service(), ACCOUNT, key)
    except Exception as exc:
        raise KeyStoreError(
            f"Windows Credential Manager did not save the key ({type(exc).__name__})"
        ) from None


def forget() -> None:
    try:
        store = _store()
        if store.get_password(_service(), ACCOUNT) is not None:
            store.delete_password(_service(), ACCOUNT)
    except Exception as exc:
        raise KeyStoreError(
            f"Windows Credential Manager did not remove the key ({type(exc).__name__})"
        ) from None


def take_from_environment() -> None:
    """Move the key out of this process's environment. Call once, before any child process is started."""
    global _from_env
    _from_env = os.environ.pop(ENV_NAME, "").strip() or _from_env


def current() -> tuple[str, Source]:
    """The key to use and where it came from. A key saved in Settings beats the environment variable."""
    try:
        key = saved()
    except KeyStoreError:
        key = ""
    if key:
        return key, Source.SAVED
    if _from_env:
        return _from_env, Source.ENVIRONMENT
    return "", Source.NONE


def with_key(env: Mapping[str, str], key: str) -> dict[str, str]:
    """``env`` plus the key, for the one kind of child process that may have it: the engine."""
    return {**env, ENV_NAME: key}


def for_restart(env: Mapping[str, str]) -> dict[str, str]:
    """``env`` for a new Updraft replacing this one: it gets back what ``take_from_environment`` removed."""
    return with_key(env, _from_env) if _from_env else dict(env)
