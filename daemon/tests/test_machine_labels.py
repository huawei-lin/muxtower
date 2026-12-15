"""The owner's label for a machine (`nodes/labels.py`): shown in place of its name, which stays its key."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux
from tests.test_teams import _tool


def _label(client: TestClient, headers: dict[str, str], machine: str, label: str | None) -> object:
    return client.patch(f"/v1/machines/{machine}", headers=headers, json={"label": label})


def test_a_label_is_set_shown_and_cleared(app: FastAPI, client: TestClient, auth: dict[str, str]) -> None:
    hub = app.state.daemon_name
    node, _ = app.state.nodes.claim("build-box")
    said = _label(client, auth, node, "  Lab ")
    assert said.status_code == 200 and said.json() == {"name": node, "label": "Lab"}, said.text
    assert [n["label"] for n in client.get("/v1/nodes", headers=auth).json()] == ["Lab"]
    assert _label(client, auth, hub, "Desk").status_code == 200
    assert client.get("/v1/me", headers=auth).json()["machine_label"] == "Desk"
    with app.state.machine_labels.db.connect() as conn:
        audit = [r["detail"] for r in conn.execute("SELECT detail FROM audit_log WHERE action = 'machine-label'")]
    assert f"{node}: {node} → Lab" in audit
    assert _label(client, auth, hub, None).json()["label"] is None  # cleared: the name is shown again
    assert client.get("/v1/me", headers=auth).json()["machine_label"] is None
    app.state.nodes.revoke(node)  # removed: its label goes with it
    assert app.state.machine_labels.label(node) is None


def test_a_label_means_one_machine(app: FastAPI, client: TestClient, auth: dict[str, str]) -> None:
    hub = app.state.daemon_name
    node, _ = app.state.nodes.claim("build-box")
    assert _label(client, auth, node, "Lab").status_code == 200
    assert _label(client, auth, hub, "lab").status_code == 409  # another machine's label
    assert _label(client, auth, hub, node.upper()).status_code == 409  # another machine's name
    assert _label(client, auth, node, "x" * 41).status_code == 400
    assert _label(client, auth, node, "a\x15b").status_code in (400, 422)
    assert _label(client, auth, "nowhere", "Lab").status_code == 404


def test_only_a_device_labels_a_machine(app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path) -> None:
    cli = {"Authorization": f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"}
    assert _label(client, cli, app.state.daemon_name, "Desk").status_code == 409
    session = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="w"))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == session.tmux_session)
    agent = {"Authorization": f"Bearer {pane.env['MUXTOWER_MCP_TOKEN']}"}
    assert _label(client, agent, app.state.daemon_name, "Desk").status_code == 401


def test_sessions_and_agents_see_the_label_and_may_give_it(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    hub = app.state.daemon_name
    node, _ = app.state.nodes.claim("build-box")
    _label(client, auth, hub, "Desk")
    _label(client, auth, node, "Lab")
    session = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="w"))
    listed = next(s for s in client.get("/v1/sessions", headers=auth).json() if s["id"] == session.id)
    assert (listed["machine"], listed["machine_label"]) == (hub, "Desk")  # the key stays
    pane = next(p for p in tmux.panes.values() if p.info.session_name == session.tmux_session)
    token = str(pane.env["MUXTOWER_MCP_TOKEN"])
    assert "@Desk" in _tool(client, token, "my_team")
    tools = app.state.mcp.session_tools
    assert tools._node("lab") == node and tools._node(f"@{node}") == node and tools._node("Desk") is None
    refused = _tool(client, token, "start_session", runtime="claude", machine="elsewhere")
    assert f"Lab ({node})" in refused and "Desk (" in refused, refused


def test_a_node_joining_later_never_takes_a_label_or_the_hubs_name(
    app: FastAPI, client: TestClient, auth: dict[str, str]
) -> None:
    hub = app.state.daemon_name
    assert _label(client, auth, hub, "build-box").status_code == 200
    node, _ = app.state.nodes.claim("Build Box")
    assert node == "build-box-2"
    assert app.state.mcp.session_tools._node("build-box") is None  # still the hub
    named_like_the_hub, _ = app.state.nodes.claim(hub)
    assert named_like_the_hub != hub  # its sessions' ids (name~…) never collide with the hub's


def test_a_refusal_says_which_machine_holds_it_and_stale_labels_go(
    app: FastAPI, client: TestClient, auth: dict[str, str]
) -> None:
    node, _ = app.state.nodes.claim("build-box")
    _label(client, auth, node, "Lab")
    refused = _label(client, auth, app.state.daemon_name, "lab")
    assert refused.status_code == 409 and f"Lab ({node})" in refused.text, refused.text
    labels = app.state.machine_labels
    assert labels.keep_only([app.state.daemon_name]) == [node]  # the hub renamed in config, a node gone
    assert labels.label(node) is None
