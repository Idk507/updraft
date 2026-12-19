"""Where the API key may be: Credential Manager and the engine's environment, nowhere else (INV-9)."""

import os
from pathlib import Path
from typing import Any

import pytest
from updraft_host import __main__ as app
from updraft_host import keys, launch, preferences
from updraft_host.input import allowlist
from updraft_host.tools import clean_env

PLACEHOLDER = "nvapi-placeholder-for-tests"


class FakeStore:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        return self.items.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        self.items[service, account] = value

    def delete_password(self, service: str, account: str) -> None:
        del self.items[service, account]


@pytest.fixture(autouse=True)
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    fake = FakeStore()
    monkeypatch.setattr(keys, "_store", lambda: fake)
    monkeypatch.setattr(keys, "_from_env", "")
    monkeypatch.delenv(keys.ENV_NAME, raising=False)
    return fake


@pytest.mark.safety
def test_inv9_the_key_leaves_the_host_environment_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(keys.ENV_NAME, PLACEHOLDER)
    keys.take_from_environment()
    assert keys.ENV_NAME not in os.environ
    assert keys.current() == (PLACEHOLDER, keys.Source.ENVIRONMENT)


@pytest.mark.safety
def test_inv9_only_the_engine_is_started_with_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class Process:
        stdout = iter(["UPDRAFT_ENGINE_PORT 4321\n"])

    def popen(argv: list[str], **kwargs: Any) -> Process:
        seen["argv"], seen["env"] = argv, kwargs["env"]
        return Process()

    monkeypatch.setattr(app.subprocess, "Popen", popen)
    _process, port = app.start_engine("token", PLACEHOLDER)
    assert port == 4321
    assert seen["env"][keys.ENV_NAME] == PLACEHOLDER
    assert PLACEHOLDER not in " ".join(seen["argv"])
    assert keys.ENV_NAME not in os.environ


@pytest.mark.safety
def test_inv9_a_terminal_command_does_not_inherit_the_key() -> None:
    env = clean_env(keys.with_key({"PATH": "x", "_PYI_ARCHIVE_FILE": "y"}, PLACEHOLDER))
    assert env == {"PATH": "x"}


def test_a_saved_key_beats_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(keys.ENV_NAME, "nvapi-from-the-environment")
    keys.take_from_environment()
    keys.save(PLACEHOLDER)
    assert keys.current() == (PLACEHOLDER, keys.Source.SAVED)
    keys.forget()
    assert keys.current() == ("nvapi-from-the-environment", keys.Source.ENVIRONMENT)


def test_a_restart_gets_the_environment_key_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(keys.ENV_NAME, PLACEHOLDER)
    keys.take_from_environment()
    assert keys.for_restart(os.environ)[keys.ENV_NAME] == PLACEHOLDER


@pytest.mark.parametrize("bad", ["", "short", "has a space in it", "line\nbreak-in-it", "ключ-ключ-ключ"])
def test_something_that_cannot_be_a_key_is_not_saved(bad: str, store: FakeStore) -> None:
    with pytest.raises(keys.KeyStoreError):
        keys.save(bad)
    assert not store.items


@pytest.mark.safety
def test_inv9_a_store_failure_does_not_repeat_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken(FakeStore):
        def set_password(self, service: str, account: str, value: str) -> None:
            raise OSError(f"could not write {value}")

    monkeypatch.setattr(keys, "_store", Broken)
    with pytest.raises(keys.KeyStoreError) as caught:
        keys.save(PLACEHOLDER)
    assert PLACEHOLDER not in str(caught.value)
    assert caught.value.__cause__ is None


@pytest.mark.parametrize(
    "content", ["", "not json", "[]", '{"version": 2, "mode": "everything"}', '{"version": 2, "mode": 1}']
)
def test_a_damaged_or_unclear_settings_file_means_watch_only(
    content: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "settings.json"
    path.write_text(content, encoding="utf-8")
    monkeypatch.setenv(preferences.PATH_ENV, str(path))
    assert preferences.load().mode == "watch"


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (None, "drive"),  # a fresh install acts (ADR 0012)
        ('{"mode": "watch"}', "drive"),  # written before there was a choice: Watch-only was only the default
        ('{"version": 2, "mode": "watch"}', "watch"),  # a real choice
        ('{"version": 2, "mode": "drive"}', "drive"),
    ],
)
def test_adr0012_updraft_acts_unless_watch_only_was_chosen(
    content: str | None, expected: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "settings.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    monkeypatch.setenv(preferences.PATH_ENV, str(path))
    assert preferences.load().mode == expected


def test_a_saved_choice_survives_a_reload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(preferences.PATH_ENV, str(tmp_path / "settings.json"))
    preferences.save(preferences.Preferences(mode="watch"))
    assert preferences.load().mode == "watch"


def test_the_chosen_mode_is_remembered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(preferences.PATH_ENV, str(tmp_path / "new" / "settings.json"))
    preferences.save(preferences.Preferences(mode="drive"))
    assert preferences.load().mode == "drive"


@pytest.mark.safety
@pytest.mark.parametrize("process", ["Updraft.exe", "UpdraftWorker.exe"])
def test_inv7_updraft_never_acts_in_its_own_windows(process: str) -> None:
    window = allowlist.TargetWindow(1, 2, "Updraft settings", process)
    assert not allowlist.allowed(window, [process])


def test_packaged_children_are_the_worker_program(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launch.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launch.sys, "executable", r"C:\Apps\Updraft\Updraft.exe")
    assert launch.worker("guard") == [r"C:\Apps\Updraft\UpdraftWorker.exe", "guard"]
    assert launch.app() == [r"C:\Apps\Updraft\Updraft.exe"]
