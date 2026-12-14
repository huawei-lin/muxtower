"""A runtime's display name: its TOML's `label` (Shipped), given by `RuntimeInfo.label` (the source of truth)
and copied onto each session as `runtime_label`, a display convenience. A daemon or node too old to send one
leaves it out: the hub fills it from its own runtimes where it knows the runtime, and clients show `runtime`."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.decorate import decorate
from muxtower.sessions.models import CreateSession, Session
from muxtower.sessions.ports import SessionSource
from tests.test_notify_text import CAPS, session


def test_each_runtime_says_its_label(client: TestClient, auth: dict[str, str]) -> None:
    labels = {r["name"]: r["label"] for r in client.get("/v1/runtimes", headers=auth).json()}
    assert labels["claude-code"] == "Claude Code" and labels["codex"] == "Codex" and labels["opencode"] == "OpenCode"


def test_a_session_carries_its_runtimes_label(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    app = make_app()
    made = app.state.sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path), name="Plan the launch"))
    assert app.state.directory.get(made.id).runtime_label == "Codex"


def test_an_older_nodes_session_gets_the_hubs_label_or_none(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    old = Session.model_validate(  # as an older node sends it: no runtime_label in the JSON at all
        session(id="mac~b2", node="mac", machine="mac", source=SessionSource.LAUNCHED, runtime="codex").model_dump(
            mode="json", exclude={"runtime_label"}
        )
    )
    assert old.runtime_label is None
    assert decorate(old, app.state.directory).runtime_label == "Codex"
    unknown = old.model_copy(update={"runtime": "aider"})  # a runtime this hub does not have
    assert decorate(unknown, app.state.directory).runtime_label is None
    newer = old.model_copy(update={"runtime_label": "Codex (nightly)"})  # the node's own say is kept
    assert decorate(newer, app.state.directory).runtime_label == "Codex (nightly)"


def test_an_override_without_a_label_keeps_the_shipped_one_and_an_empty_one_falls_back(tmp_path: Path) -> None:
    (tmp_path / "codex.toml").write_text('name = "codex"\nbinary = "codex"\n')
    (tmp_path / "shell.toml").write_text('name = "shell"\nbinary = "sh"\nlabel = ""\n')
    loaded = load_runtimes(tmp_path)
    assert loaded["codex"].config.label == "Codex"  # Shipped: a copy made before the field keeps it
    assert loaded["shell"].config.label is None


def test_a_label_too_long_in_a_copy_drops_only_the_label(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    long = "x" * 41
    (tmp_path / "codex.toml").write_text(f'name = "codex"\nbinary = "codex"\nlabel = "{long}"\nenter_delay = 0.5\n')
    codex = load_runtimes(tmp_path)["codex"]
    assert codex.source.endswith("+user:codex.toml")  # the owner's file, kept
    assert codex.config.enter_delay == 0.5 and codex.config.display_label == "Codex"  # the shipped label (D7)
    assert "ignoring label in runtime file codex.toml" in caplog.text and long not in caplog.text
    (tmp_path / "codex.toml").write_text(f'replace = true\nname = "codex"\nbinary = "codex"\nlabel = "{long}"\n')
    assert load_runtimes(tmp_path)["codex"].config.label is None  # replacing: no label, as before


def test_display_label_is_the_label_else_the_name(tmp_path: Path) -> None:
    shipped = load_runtimes(None)
    assert shipped["claude-code"].config.display_label == "Claude Code"
    (tmp_path / "shell.toml").write_text('name = "shell"\nbinary = "sh"\n')
    assert load_runtimes(tmp_path)["shell"].config.display_label == "shell"


def test_an_older_nodes_codex_threads_still_say_archiving_ends_them_in_codex(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()

    def from_node(source: SessionSource, caps_sent: dict[str, object]) -> Session:
        sent = session(id="mac~t1", node="mac", machine="mac", source=source, runtime="codex").model_dump(mode="json")
        sent["capabilities"] = caps_sent
        return decorate(Session.model_validate(sent), app.state.directory)

    older = {k: v for k, v in CAPS.model_dump(mode="json").items() if k != "archive_ends_agent_history"}
    assert from_node(SessionSource.CODEX, older).capabilities.archive_ends_agent_history
    assert from_node(SessionSource.CODEX_SHARED, older).capabilities.archive_ends_agent_history
    assert not from_node(SessionSource.LAUNCHED, older).capabilities.archive_ends_agent_history  # a pane: no
    newer = {**older, "archive_ends_agent_history": False}  # a newer node's own say is kept
    assert not from_node(SessionSource.CODEX, newer).capabilities.archive_ends_agent_history
