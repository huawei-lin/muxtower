"""A runtime's display name: its TOML's `label` (Shipped), given by `RuntimeInfo.label` (the source of truth)
and copied onto each session as `runtime_label`, a display convenience. A daemon or node too old to send one
leaves it out: the hub fills it from its own runtimes where it knows the runtime, and clients show `runtime`."""

from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.decorate import decorate
from muxtower.sessions.models import CreateSession, Session
from muxtower.sessions.ports import SessionSource
from tests.test_notify_text import session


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
