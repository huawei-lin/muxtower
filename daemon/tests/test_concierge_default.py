"""The concierge's default (`concierge/default.py`, `app.py` concierge_wanted): on for a fresh hub with a signed-in
runtime that can host it, never on a node; latched, so that only an explicit off ever ends one; and an upgrade never
starts one (PM decision A): an upgraded hub where nothing set it gets it set off, once, with the migration, which is
then offered to the owner once."""

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.concierge.default import KEY, UPGRADE, UPGRADE_FILE, VERSION, upgrade_default
from muxtower.config import load_settings
from muxtower.infra.db import Database
from tests.fakes import FakeTmux


def home(tmp_path: Path) -> dict[str, object]:
    return {"concierge.cwd": tmp_path / "home"}


def _db(tmp_path: Path) -> Database:
    return Database(tmp_path / "state" / "muxtower.db")


def _stored(tmp_path: Path) -> list[tuple[str, str]]:
    with _db(tmp_path).connect() as conn:
        rows = conn.execute("SELECT value, updated_by FROM settings_values WHERE key = ?", (KEY,)).fetchall()
    return [(r["value"], r["updated_by"]) for r in rows]


def _audited(tmp_path: Path) -> list[tuple[str, str]]:
    with _db(tmp_path).connect() as conn:
        rows = conn.execute("SELECT actor, detail FROM audit_log WHERE detail LIKE ?", (f"{KEY}=%",)).fetchall()
    return [(r["actor"], r["detail"]) for r in rows]


def _as_before_this_release(tmp_path: Path) -> None:
    """The database as a release before this one left it: every migration but the marker applied."""
    with _db(tmp_path).connect() as conn:
        conn.execute("DELETE FROM schema_migrations WHERE version = ?", (VERSION,))
        conn.execute("DELETE FROM settings_values WHERE key = ?", (KEY,))
        conn.execute("DELETE FROM audit_log")


def _view(app: FastAPI) -> Any:
    return next(v for v in app.state.feature_settings.views() if v.key == KEY)


def _join(tmp_path: Path) -> None:
    hub = {"url": "https://hub.example", "name": "build-box", "token": "x"}
    (tmp_path / "state" / "hub.json").write_text(json.dumps(hub))


# --- the computed default --------------------------------------------------------------------------------------


@pytest.mark.usefixtures("signed_in")
def test_a_fresh_hub_with_a_signed_in_runtime_that_hosts_it_has_it_on_and_starts_it(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    app = make_app(**home(tmp_path))
    view = _view(app)
    assert view.value is True and view.source == "default" and view.applies == "now" and not view.offer
    assert app.state.concierge.ensure() is True and app.state.concierge.session_id


def test_with_no_signed_in_runtime_it_is_off_and_none_starts(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    app = make_app(**home(tmp_path))  # `signed_out`: the conftest's default
    assert _view(app).value is False
    assert app.state.concierge.ensure() is False and app.state.concierge.session_id is None


@pytest.mark.usefixtures("signed_in")
def test_on_a_node_it_is_off_and_none_starts(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    make_app()
    _join(tmp_path)
    app = make_app(**home(tmp_path))
    assert _view(app).value is False
    assert app.state.concierge.ensure() is False and app.state.concierge.session_id is None


@pytest.mark.usefixtures("signed_in")
def test_set_in_the_file_or_from_the_app_it_is_what_was_set(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    app = make_app(**home(tmp_path), **{KEY: False})
    assert _view(app).value is False and _view(app).source == "config_file"
    assert app.state.concierge.ensure() is False
    app = make_app(**home(tmp_path))
    app.state.feature_settings.change({KEY: False}, "phone")
    assert _view(app).value is False and _view(app).source == "app"
    assert app.state.concierge.ensure() is False


# --- latched (M2): only an explicit off ends one -----------------------------------------------------------------


def test_a_computed_false_never_archives_an_explicit_false_does(
    make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    signed = [True]
    monkeypatch.setattr("muxtower.app.signed_in", lambda _spec: signed[0])
    app = make_app(**home(tmp_path))
    concierge = app.state.concierge
    assert concierge.ensure() is True  # a computed true starts it
    running = concierge.session_id
    signed[0] = False  # its login lapses
    assert concierge.ensure() is False and concierge.session_id == running
    assert app.state.sessions.repo.get(running) is not None and app.state.directory.concierge_id == running
    _join(tmp_path)  # the hub joins another as its node: nothing ends either
    assert concierge.ensure() is False and app.state.sessions.repo.get(running) is not None
    (tmp_path / "state" / "hub.json").unlink()
    app.state.feature_settings.change({KEY: False}, "phone")  # the owner turns it off: archived (ended, kept)
    assert concierge.ensure() is True and concierge.session_id is None
    assert app.state.sessions.repo.get(running) is None and app.state.directory.concierge_id is None
    assert concierge.ensure() is False  # nothing more to do


@pytest.mark.usefixtures("signed_in")
def test_turning_it_on_or_off_wakes_its_loop(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    app = make_app(**home(tmp_path))
    published: list[str] = []

    class Bus:
        def publish(self, topic: str, _data: object) -> None:
            published.append(topic)

    app.state.concierge._bus = Bus()
    app.state.feature_settings.change({KEY: False}, "phone")
    assert published == ["concierge"]


# --- an upgrade never starts one (decision A) --------------------------------------------------------------------


@pytest.mark.usefixtures("signed_in")
def test_a_fresh_install_stores_nothing_whether_or_not_the_file_sets_it(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    make_app()
    assert _stored(tmp_path) == [] and _audited(tmp_path) == []
    make_app(**{KEY: True})
    assert _stored(tmp_path) == []


@pytest.mark.usefixtures("signed_in")
def test_an_upgraded_hub_where_nothing_set_it_has_it_off_once_and_offered(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    make_app()
    _as_before_this_release(tmp_path)
    app = make_app(**home(tmp_path))
    assert _stored(tmp_path) == [("false", UPGRADE)] and _audited(tmp_path) == [(UPGRADE, f"{KEY}=false")]
    view = _view(app)
    assert view.value is False and view.source == "app" and view.offer is True
    assert app.state.concierge.ensure() is False and app.state.concierge.session_id is None
    make_app(**home(tmp_path))  # a second start: nothing more written
    assert _stored(tmp_path) == [("false", UPGRADE)] and len(_audited(tmp_path)) == 1


@pytest.mark.usefixtures("signed_in")
def test_an_upgraded_hub_whose_file_sets_it_keeps_the_files_value_stored(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    make_app()
    _as_before_this_release(tmp_path)
    app = make_app(**home(tmp_path), **{KEY: True})
    assert _stored(tmp_path) == [("true", UPGRADE_FILE)]
    assert _view(app).source == "config_file" and not _view(app).offer
    assert app.state.concierge.ensure() is True  # the file says on: it starts


@pytest.mark.usefixtures("signed_in")
def test_an_upgraded_hub_with_a_value_stored_keeps_it(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    app = make_app()
    app.state.feature_settings.change({KEY: True}, "phone")
    with _db(tmp_path).connect() as conn:
        conn.execute("DELETE FROM schema_migrations WHERE version = ?", (VERSION,))
    make_app()
    assert _stored(tmp_path) == [("true", "phone")]


def test_a_failure_in_the_hook_leaves_the_row_the_audit_and_the_marker_unwritten_until_the_next_start(
    tmp_path: Path, tmux: FakeTmux
) -> None:
    settings = load_settings(config_file=tmp_path / "none.toml", env={}, overrides={"state_dir": tmp_path / "state"})
    db = _db(tmp_path)
    db.migrate()
    _as_before_this_release(tmp_path)
    hook = upgrade_default(settings)

    def failing(conn: sqlite3.Connection, fresh: bool) -> None:
        hook(conn, fresh)
        raise RuntimeError("the machine went down")

    with pytest.raises(RuntimeError):
        db.migrate(after={VERSION: failing})
    with db.connect() as conn:
        marker = conn.execute("SELECT 1 FROM schema_migrations WHERE version = ?", (VERSION,)).fetchone()
    assert marker is None and _stored(tmp_path) == [] and _audited(tmp_path) == []
    db.migrate(after={VERSION: hook})
    assert _stored(tmp_path) == [("false", UPGRADE)] and len(_audited(tmp_path)) == 1


# --- the offer ---------------------------------------------------------------------------------------------------


def test_the_offer_needs_a_capable_hub_and_either_answer_ends_it_for_every_device(
    make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    signed = [False]
    monkeypatch.setattr("muxtower.app.signed_in", lambda _spec: signed[0])
    make_app()
    _as_before_this_release(tmp_path)
    app = make_app(**home(tmp_path))
    assert _view(app).offer is False  # nothing here could run it
    signed[0] = True
    assert _view(app).offer is True
    app.state.feature_settings.change({KEY: False}, "phone")  # Not now
    assert _view(app).offer is False and _stored(tmp_path) == [("false", "phone")]
