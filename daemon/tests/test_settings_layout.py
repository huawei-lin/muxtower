"""Where the app shows each setting (`settings/layout.py`, `Field.group`): every catalog key placed in a known group,
none in the app's own `device.*` keys, a node's settings placed by the hub only where the node says nothing."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.builders import first_usable
from muxtower.settings.catalog import DEVICE_PREFIX, FIELDS, Field, check_fields
from muxtower.settings.layout import CATEGORIES, GROUPS, OTHER_GROUP


def _client(app: FastAPI) -> tuple[TestClient, dict[str, str]]:
    _, token = app.state.tokens.create("phone")
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def test_every_setting_is_in_a_known_group_and_every_group_in_a_known_category() -> None:
    groups = [g.id for g in GROUPS]
    assert len(groups) == len(set(groups))
    assert {g.category for g in GROUPS} <= {c.id for c in CATEGORIES}
    assert all(f.group in groups for f in FIELDS)
    assert not [f.key for f in FIELDS if f.key.startswith(DEVICE_PREFIX)]


@pytest.mark.parametrize(
    ("field", "why"),
    [
        (Field("x.y", "X", "X", "bool", "now", group="nowhere.at_all"), "no group"),
        (Field("device.wheel", "X", "X", "bool", "now", group="sessions.list"), "the app's own"),
        (Field("x.y", "X", "X", "bool", "now", group="sessions.list", switch_off="off"), "switch_off"),
        (Field("notify.x", "X", "X", "bool", "now", group="sessions.restart"), "mixed is False"),
    ],
)
def test_the_catalog_refuses_a_misplaced_setting(field: Field, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        check_fields((*FIELDS, field))


def test_the_page_comes_with_the_settings_each_placed(make_app: Callable[..., FastAPI]) -> None:
    client, auth = _client(make_app())
    listed = client.get("/v1/settings", headers=auth).json()
    assert [c["id"] for c in listed["layout"]["categories"]][0] == "notifications"
    by_id = {g["id"]: g for g in listed["layout"]["groups"]}
    assert by_id["voice.dictation"]["category"] == "voice" and by_id["voice.dictation"]["panels"] == ["dictionary"]
    rows = {s["key"]: s for s in listed["settings"]}
    assert by_id["teams.inbox"]["title"] == "Todo"
    for key in ("inbox.cleanup", "inbox.stale_days", "inbox.due_hour", "inbox.timezone"):
        assert (rows[key]["group"], rows[key]["section"]) == ("teams.inbox", "Todo")
    assert (rows["asr.model"]["group"], rows["asr.model"]["more"]) == ("voice.dictation", True)
    assert rows["summaries.provider"]["switch_off"] == "off"
    assert all(s["group"] in by_id for s in listed["settings"])  # launch.args.<runtime> too
    # What an older app groups by is still there.
    assert rows["recovery.mode"]["section"] == "After a restart"


def test_turning_a_choice_on_picks_the_first_runtime_installed_and_signed_in_here(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Spec:
        def __init__(self, binary: str) -> None:
            self.binary = binary

    class Runtime:
        def __init__(self, binary: str) -> None:
            self.config = Spec(binary)

    runtimes: Any = {"first": Runtime("first-cli"), "second": Runtime("second-cli")}
    names = {"off": "Off", "first": "First", "second": "Second"}
    installed = {"second-cli"}
    signed = {"first-cli", "second-cli"}
    monkeypatch.setattr("muxtower.builders.shutil.which", lambda b: f"/bin/{b}" if b in installed else None)
    monkeypatch.setattr("muxtower.builders.signed_in", lambda spec: spec.binary in signed)
    assert first_usable(runtimes, names) == "second"
    installed.add("first-cli")
    signed.discard("first-cli")  # installed, not signed in: passed over
    assert first_usable(runtimes, names) == "second"
    installed.clear()
    assert first_usable(runtimes, names) is None


def test_the_hub_places_a_nodes_settings_only_where_the_node_says_nothing(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = make_app(state_dir=tmp_path / "hub")
    view = {"label": "x", "help": "", "kind": "bool", "choices": [], "value": True, "default": True,
            "source": "default", "applies": "now", "pending": False}  # fmt: skip
    from_node = [
        {**view, "key": "recovery.mode", "section": "After a restart"},  # an older node: no place
        {**view, "key": "codex.model", "section": "Codex", "group": "sessions.attachments", "more": False},
        {**view, "key": "newer.thing", "section": "Newer"},  # a key this hub does not know
        {**view, "key": "archive.hide_after_days", "section": "Archive", "group": "sessions.newer_group"},
        {**view, "key": "newest.thing", "section": "Newest", "group": "sessions.newest_group"},
        {
            **view,
            "key": "summaries.provider",
            "section": "Summaries",
            "group": "voice.read_aloud",
            "switch_off": "off",
            "switch_on": None,
        },  # fmt: skip
        {**view, "key": "tts.voice", "section": "Read aloud voice"},  # acts only on the hub
    ]
    monkeypatch.setattr(hub.state.node_sessions, "call", lambda *_, **__: from_node)
    client, auth = _client(hub)
    rows = {s["key"]: s for s in client.get("/v1/settings", params={"node": "laptop"}, headers=auth).json()["settings"]}
    assert (rows["recovery.mode"]["group"], rows["recovery.mode"]["more"]) == ("sessions.restart", False)
    assert rows["codex.model"]["group"] == "sessions.attachments"  # the node's own, kept
    assert rows["newer.thing"]["group"] == OTHER_GROUP
    # A group this hub's app has never heard of (a newer node's): placed by the hub's catalog, else under Other.
    assert rows["archive.hide_after_days"]["group"] == "sessions.archive"
    assert rows["newest.thing"]["group"] == OTHER_GROUP
    assert rows["summaries.provider"]["switch_on"] is None  # the node's to say: none of its runtimes summarize
    assert "tts.voice" not in rows
