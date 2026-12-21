"""Launch settings per runtime (`launch.mode`, `launch.args.<runtime>`): the keys from before taken as aliases
and kept in step, a bad entry dropped with a log (never the daemon), and trigger start modes from each
runtime's TOML."""

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.config import LaunchSettings
from muxtower.errors import Conflict, Invalid
from muxtower.runtimes.spec import load_runtimes


def _client(app: FastAPI) -> tuple[TestClient, dict[str, str]]:
    _, token = app.state.tokens.create("phone")
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def _views(app: FastAPI) -> dict[str, Any]:
    return {v.key: v for v in app.state.feature_settings.views()}


def _stored(app: FastAPI) -> dict[str, Any]:
    with app.state.feature_settings.db.connect() as conn:
        rows = conn.execute("SELECT key, value FROM settings_values").fetchall()
    return {row["key"]: json.loads(row["value"]) for row in rows}


def test_the_config_files_old_keys_are_read_as_aliases_the_new_ones_winning() -> None:
    launch = LaunchSettings.model_validate(
        {"claude_code_mode": "acceptEdits", "codex_args": ["--model", "o3"], "mode": {"codex": "full-auto"}}
    )
    assert launch.of("claude-code") == ("acceptEdits", []) and launch.of("codex") == ("full-auto", ["--model", "o3"])
    both = LaunchSettings.model_validate({"codex_mode": "untrusted", "mode": {"codex": "on-request"}})
    assert both.of("codex")[0] == "on-request"
    assert LaunchSettings().of("opencode") == ("agent", [])


def test_an_entry_of_the_wrong_shape_is_dropped_with_a_log_never_the_table(caplog: pytest.LogCaptureFixture) -> None:
    launch = LaunchSettings.model_validate(
        {"mode": {"codex": 3, "claude-code": "plan"}, "args": {"codex": "--yolo", "opencode": ["--x"]}}
    )
    assert launch.mode == {"claude-code": "plan"} and launch.args == {"opencode": ["--x"]}
    assert "ignoring launch.mode for codex" in caplog.text and "ignoring launch.args for codex" in caplog.text
    assert "--yolo" not in caplog.text  # never a value: arguments may hold anything


def test_a_runtime_this_daemon_lacks_or_a_mode_it_has_not_is_left_out_as_it_starts(
    make_app: Callable[..., FastAPI], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    app = make_app(
        launch={"mode": {"aider": "x", "codex": "warp-speed", "claude-code": "plan"}, "args": {"aider": ["-v"]}}
    )
    assert app.state.settings.launch.mode == {"claude-code": "plan"} and app.state.settings.launch.args == {}
    for dropped in ("launch.mode.aider", "launch.mode.codex", "launch.args.aider"):
        assert dropped in caplog.text


def test_the_settings_list_one_mode_per_runtime_and_arguments_for_each(make_app: Callable[..., FastAPI]) -> None:
    views = _views(make_app())
    mode = views["launch.mode"]
    assert mode.kind == "per_runtime" and mode.value == {} and mode.default == {}
    assert set(mode.runtime_choices) >= {"claude-code", "codex", "opencode"}
    assert mode.runtime_labels["claude-code"] == "Claude Code"
    assert (
        views["launch.args.opencode"].kind == "args"
        and views["launch.args.opencode"].label == "OpenCode extra arguments"
    )
    assert not [k for k in views if k.startswith(("launch.claude_code", "launch.codex_"))]  # only the new keys


def test_saving_the_new_keys_keeps_the_old_ones_in_step(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    client, auth = _client(app)
    answer = client.patch(
        "/v1/settings",
        json={
            "values": {"launch.mode": {"codex": "untrusted", "opencode": "agent"}, "launch.args.codex": "--model o3"}
        },
        headers=auth,
    )
    assert answer.status_code == 200, answer.text
    assert app.state.settings.launch.of("codex") == ("untrusted", ["--model", "o3"])
    stored = _stored(app)
    assert stored["launch.codex_mode"] == "untrusted" and stored["launch.codex_args"] == ["--model", "o3"]
    assert "launch.claude_code_mode" not in stored  # claude-code not named: the old key is its default too
    client.patch("/v1/settings", json={"values": {"launch.mode": None, "launch.args.codex": ""}}, headers=auth)
    assert not [k for k in _stored(app) if k.startswith("launch.")]
    assert app.state.settings.launch.of("codex") == ("agent", [])


def test_an_old_key_written_is_taken_as_its_new_one(make_app: Callable[..., FastAPI]) -> None:
    """An older hub (or app) writing to this daemon: the keys it knows still change the setting."""
    app = make_app()
    app.state.feature_settings.change({"launch.mode": {"codex": "untrusted"}}, "phone")
    app.state.feature_settings.change(
        {"launch.claude_code_mode": "acceptEdits", "launch.claude_code_args": ["--model", "opus"]}, "old hub"
    )
    launch = app.state.settings.launch
    assert launch.mode == {"codex": "untrusted", "claude-code": "acceptEdits"}  # the other runtime's kept
    assert launch.args == {"claude-code": ["--model", "opus"]}
    assert _views(app)["launch.mode"].value == {"codex": "untrusted", "claude-code": "acceptEdits"}
    app.state.feature_settings.change({"launch.codex_mode": "agent"}, "old hub")
    assert launch.mode == {"claude-code": "acceptEdits"} and "launch.codex_mode" not in _stored(app)
    with pytest.raises(Invalid, match="no permission mode"):
        app.state.feature_settings.change({"launch.codex_mode": "warp-speed"}, "old hub")


def test_an_old_key_saved_later_by_an_older_daemon_counts_after_a_downgrade_and_back(
    make_app: Callable[..., FastAPI],
) -> None:
    app = make_app()
    app.state.feature_settings.change({"launch.mode": {"codex": "untrusted"}}, "phone")
    with app.state.feature_settings.db.connect() as conn:  # the older daemon saves only its own key, later
        conn.execute(
            "UPDATE settings_values SET value = ?, updated_at = '9999-01-01' WHERE key = 'launch.codex_mode'",
            (json.dumps("full-auto"),),
        )
    again = make_app()
    assert again.state.settings.launch.of("codex")[0] == "full-auto"
    assert _views(again)["launch.mode"].value == {"codex": "full-auto"}
    with again.state.feature_settings.db.connect() as conn:  # one entry no mode name: only it is left out
        conn.execute("UPDATE settings_values SET value = '7' WHERE key = 'launch.codex_mode'")
        conn.execute(
            "UPDATE settings_values SET value = ? WHERE key = 'launch.mode'", (json.dumps({"claude-code": "plan"}),)
        )
        conn.execute(
            "INSERT INTO settings_values (key, value, updated_at, updated_by) VALUES ('launch.claude_code_mode',"
            " '\"plan\"', '0000', 'x')"
        )
    assert make_app().state.settings.launch.mode == {"claude-code": "plan"}


def test_an_old_key_in_the_config_file_makes_the_new_one_the_files(make_app: Callable[..., FastAPI]) -> None:
    app = make_app(launch={"codex_mode": "on-request"})
    views = _views(app)
    assert views["launch.mode"].source == "config_file" and views["launch.mode"].value == {"codex": "on-request"}
    with pytest.raises(Conflict, match="config file"):
        app.state.feature_settings.change({"launch.mode": {"codex": "untrusted"}}, "phone")


def test_a_hub_and_a_node_of_either_age_change_launch_settings_over_the_link(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = make_app(state_dir=tmp_path / "node")
    hub = make_app(state_dir=tmp_path / "hub")
    monkeypatch.setattr(
        hub.state.node_sessions,
        "call",
        lambda _n, method, params, timeout=20: node.state.hub.api.handle(method, params),
    )
    client, auth = _client(hub)
    # This hub to this node: the node's own keys, as its settings list them.
    listed = client.get("/v1/settings", params={"node": "laptop"}, headers=auth).json()["settings"]
    menu = next(s for s in listed if s["key"] == "launch.mode")
    assert menu["runtime_modes"]["claude-code"] == [
        m.info().model_dump() for m in load_runtimes(None)["claude-code"].config.permission_modes
    ]
    client.patch(
        "/v1/settings",
        params={"node": "laptop"},
        json={"values": {"launch.mode": {"codex": "untrusted"}}},
        headers=auth,
    )
    assert (
        node.state.settings.launch.of("codex")[0] == "untrusted" and hub.state.settings.launch.of("codex")[0] == "agent"
    )
    # An older hub to this node: the keys it knows, taken as aliases.
    node.state.hub.api.handle("set_settings", {"values": {"launch.codex_args": ["--model", "o3"]}, "actor": "old hub"})
    assert node.state.settings.launch.of("codex") == ("untrusted", ["--model", "o3"])

    # This hub to an older node: its settings list the old keys, and those are what the app writes; the hub
    # passes them on as they are.
    sent: list[dict[str, Any]] = []
    old_view = {
        "key": "launch.codex_mode", "section": "New sessions", "label": "Codex permission mode", "help": "",
        "kind": "choice", "choices": ["agent", "untrusted"], "value": "agent", "default": "agent",
        "source": "default", "applies": "now", "pending": False,
    }  # fmt: skip

    def older_node(_n: str, method: str, params: dict[str, Any], timeout: float = 20) -> Any:
        if method == "set_settings":
            sent.append(params["values"])
        return [old_view]

    monkeypatch.setattr(hub.state.node_sessions, "call", older_node)
    shown = client.get("/v1/settings", params={"node": "old"}, headers=auth).json()["settings"]
    assert [s["key"] for s in shown] == ["launch.codex_mode"]
    client.patch(
        "/v1/settings", params={"node": "old"}, json={"values": {"launch.codex_mode": "untrusted"}}, headers=auth
    )
    assert sent == [{"launch.codex_mode": "untrusted"}]


def test_trigger_start_modes_come_from_each_runtimes_toml(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    view = _views(app)["triggers.start_mode"]
    assert view.default == {"claude-code": "auto", "codex": "on-request"} and view.value == view.default
    client, auth = _client(app)
    modes = {m["runtime"]: m for m in client.get("/v1/triggers/start-modes", headers=auth).json()}
    assert modes["claude-code"]["configured"] == "auto" and modes["opencode"]["configured"] is None


def test_a_trigger_start_mode_the_runtime_has_not_is_dropped_with_a_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "codex.toml").write_text('name = "codex"\nbinary = "codex"\ntrigger_start_mode = "warp-speed"\n')
    loaded = load_runtimes(tmp_path)
    assert loaded["codex"].config.trigger_start_mode is None
    assert "ignoring trigger_start_mode in runtime file codex.toml" in caplog.text
    assert loaded["claude-code"].config.trigger_start_mode == "auto"


def test_an_older_app_shows_the_new_launch_settings_with_what_it_knows(make_app: Callable[..., FastAPI]) -> None:
    """An app from before reads the same list: a per_runtime it renders from `runtime_choices` (a runtime by
    its name, `runtime_labels` unknown to it and ignored), arguments as any args setting; nothing it lacks."""
    older_kinds = {"choice", "bool", "number", "text", "args", "multiline", "per_runtime"}
    client, auth = _client(make_app())
    listed = client.get("/v1/settings", headers=auth).json()["settings"]
    launch = [s for s in listed if s["key"].startswith("launch.")]
    assert launch and {s["kind"] for s in launch} <= older_kinds
    mode = next(s for s in launch if s["key"] == "launch.mode")
    assert set(mode["runtime_choices"]) == set(mode["runtime_labels"]) and isinstance(mode["value"], dict)
    assert all(isinstance(s["value"], list) for s in launch if s["kind"] == "args")


def test_legacy_mode_and_args_keys_fold_for_any_installed_runtime(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    """Any runtime's legacy `launch.<runtime>_mode` / `launch.<runtime>_args` stored before the `launch.mode`
    migration (not just claude-code/codex) must fold into `launch.mode` and stay in step on later updates."""
    cfg_dir = tmp_path / "cfg"
    runtimes_dir = cfg_dir / "runtimes"
    runtimes_dir.mkdir(parents=True)
    (runtimes_dir / "custom-agent.toml").write_text(
        'name = "custom-agent"\n'
        'binary = "custom-agent"\n'
        "[[permission_modes]]\n"
        'id = "auto"\n'
        'label = "Auto"\n'
        'args = ["--mode", "auto"]\n'
        "[[permission_modes]]\n"
        'id = "bypass"\n'
        'label = "Bypass permissions"\n'
        'args = ["--dangerously-skip-permissions"]\n'
        "dangerous = true\n"
    )
    state = tmp_path / "state"
    first = make_app(state_dir=state, config_dir=cfg_dir)
    with first.state.feature_settings.db.connect() as conn:
        conn.execute(
            "INSERT INTO settings_values (key, value, updated_at, updated_by) VALUES (?, ?, ?, ?)",
            ("launch.custom_agent_mode", '"bypass"', "2026-01-01T00:00:00+00:00", "old-app"),
        )
        conn.execute(
            "INSERT INTO settings_values (key, value, updated_at, updated_by) VALUES (?, ?, ?, ?)",
            ("launch.custom_agent_args", '["--verbose"]', "2026-01-01T00:00:00+00:00", "old-app"),
        )

    restarted = make_app(state_dir=state, config_dir=cfg_dir)
    assert restarted.state.settings.launch.of("custom-agent") == ("bypass", ["--verbose"])
    views = _views(restarted)
    assert views["launch.mode"].value == {"custom-agent": "bypass"}
    assert views["launch.args.custom-agent"].value == ["--verbose"]

    # Clearing launch.mode also removes the legacy row so it does not resurrect after another restart.
    restarted.state.feature_settings.change({"launch.mode": {}}, "owner")
    again = make_app(state_dir=state, config_dir=cfg_dir)
    assert again.state.settings.launch.of("custom-agent") == ("agent", ["--verbose"])


def test_changing_node_launch_mode_updates_hub_advertised_default_mode_immediately(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Updating a node's `launch.mode` via the hub must immediately refresh `default_mode` in `/v1/nodes`
    without waiting for a node reconnect."""
    from muxtower.nodes.api import CHANGES_LIST

    assert "set_settings" in CHANGES_LIST
    node = make_app(state_dir=tmp_path / "node")
    hub = make_app(state_dir=tmp_path / "hub")
    node_name, _ = hub.state.nodes.claim("laptop")
    hub.state.nodes.nodes[node_name].record.runtimes = [
        r.model_dump(mode="json") for r in node.state.launcher.runtimes()
    ]
    monkeypatch.setattr(
        hub.state.node_sessions,
        "call",
        lambda _n, method, params, timeout=20: node.state.hub.api.handle(method, params),
    )
    client, auth = _client(hub)
    res = client.patch(
        "/v1/settings",
        params={"node": node_name},
        json={"values": {"launch.mode": {"codex": "full-auto"}}},
        headers=auth,
    )
    assert res.status_code == 200
    nodes = client.get("/v1/nodes", headers=auth).json()
    laptop = next(n for n in nodes if n["name"] == node_name)
    codex_rt = next(r for r in laptop["runtimes"] if r["name"] == "codex")
    assert codex_rt["default_mode"] == "full-auto"

    # Resetting back to default reverts default_mode immediately to "agent".
    res = client.patch(
        "/v1/settings",
        params={"node": node_name},
        json={"values": {"launch.mode": {}}},
        headers=auth,
    )
    assert res.status_code == 200
    nodes = client.get("/v1/nodes", headers=auth).json()
    laptop = next(n for n in nodes if n["name"] == node_name)
    codex_rt = next(r for r in laptop["runtimes"] if r["name"] == "codex")
    assert codex_rt["default_mode"] == "agent"


def test_permission_menus_share_the_runtime_labels(make_app: Callable[..., FastAPI]) -> None:
    client, auth = _client(make_app())
    runtimes = client.get("/v1/runtimes", headers=auth).json()
    by_name = {rt["name"]: rt["permission_modes"] for rt in runtimes}
    settings = client.get("/v1/settings", headers=auth).json()["settings"]
    for setting in settings:
        if setting["kind"] == "per_runtime":
            assert setting["runtime_modes"] == by_name
            for name, modes in by_name.items():
                assert [m["id"] for m in modes] == setting["runtime_choices"][name]
                assert all("args" not in m for m in modes)
    labels = {m["id"]: m["label"] for m in by_name["claude-code"]}
    assert labels["default"] == "Manual" and labels["dontAsk"] == "Don't Ask"
    assert labels["plan"] == "Plan" and labels["bypassPermissions"] == "Bypass permissions"
    assert [m["label"] for m in by_name["antigravity"]] == ["Plan", "Accept edits", "Auto", "Bypass permissions"]
    assert not by_name["opencode"]


def test_codex_menu_preserves_the_legacy_mode_and_the_permission_ranking() -> None:
    modes = [m.info() for m in load_runtimes(None)["codex"].config.permission_modes]
    assert [m.id for m in modes] == ["untrusted", "on-request", "approve-for-me", "full-auto", "full-access"]
    assert {m.menu_order: m.label for m in modes} == {
        1: "Ask for approval",
        2: "Approve for me",
        3: "Full Access",
        4: "Read Only",
        0: "Custom (sandboxed, never ask)",
    }


def test_removed_mode_does_not_come_back_in_the_settings_picker(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    saved = {"antigravity": "removed-mode", "codex": "on-request"}
    with app.state.feature_settings.db.connect() as conn:
        conn.execute(
            "INSERT INTO settings_values (key, value, updated_at, updated_by) VALUES ('launch.mode', ?, '2026', 'old')",
            (json.dumps(saved),),
        )
    again = make_app()
    client, auth = _client(again)
    mode = _views(again)["launch.mode"]
    assert mode.value == {"codex": "on-request"}
    assert _stored(again)["launch.mode"] == saved
    for rt in client.get("/v1/runtimes", headers=auth).json():
        assert mode.value.get(rt["name"], "agent") == rt["default_mode"]
    changed = {**mode.value, "claude-code": "plan"}
    assert client.patch("/v1/settings", headers=auth, json={"values": {"launch.mode": changed}}).status_code == 200
