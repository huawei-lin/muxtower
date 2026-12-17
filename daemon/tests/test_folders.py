"""Real-time directory completion tests (local daemon + HTTP route)."""

from pathlib import Path

from fastapi.testclient import TestClient

from muxtower.sessions.folders import complete_folders


def test_complete_folders_home_prefix_hidden_and_drilldown(tmp_path: Path) -> None:
    (tmp_path / "AgentProject" / "Unified").mkdir(parents=True)
    (tmp_path / "AgentProject" / "muxtower").mkdir(parents=True)
    (tmp_path / "alpha").mkdir()
    (tmp_path / ".config" / "muxtower").mkdir(parents=True)
    (tmp_path / "notes.txt").write_text("not a dir")

    # Empty prefix lists visible directories in home (skips dotfiles and regular files).
    root = complete_folders("", home=tmp_path)
    assert root == [str(tmp_path / "AgentProject"), str(tmp_path / "alpha")]

    # Case-insensitive relative prefix + exact dir drill-down.
    drill = complete_folders("~/agentproject", home=tmp_path)
    assert str(tmp_path / "AgentProject") in drill
    assert str(tmp_path / "AgentProject" / "muxtower") in drill
    assert str(tmp_path / "AgentProject" / "Unified") in drill

    # Trailing slash lists children only.
    children = complete_folders("~/AgentProject/", home=tmp_path)
    assert children == [str(tmp_path / "AgentProject" / "muxtower"), str(tmp_path / "AgentProject" / "Unified")]

    # Hidden folders appear when typing a dot.
    hidden = complete_folders("~/.c", home=tmp_path)
    assert hidden == [str(tmp_path / ".config")]


def test_folders_route_lists_matching_directories(client: TestClient, auth: dict[str, str], tmp_path: Path) -> None:
    (tmp_path / "proj-a").mkdir()
    (tmp_path / "proj-b").mkdir()
    (tmp_path / "other").mkdir()

    res = client.get("/v1/folders", params={"prefix": f"{tmp_path}/proj"}, headers=auth)
    assert res.status_code == 200, res.text
    assert res.json() == {"folders": [str(tmp_path / "proj-a"), str(tmp_path / "proj-b")]}


def test_folders_route_forwards_to_node_when_requested(client: TestClient, auth: dict[str, str], app: object) -> None:
    calls: list[tuple[str, str]] = []

    class FakeNodes:
        def create(self, name: str, request: object, *, continuation_source: str | None = None) -> object:
            raise AssertionError("not used")

        def list_folders(self, name: str, prefix: str) -> list[str]:
            calls.append((name, prefix))
            return ["/Users/me/AgentProject"]

    app.state.launcher.nodes = FakeNodes()  # type: ignore[attr-defined]
    res = client.get("/v1/folders", params={"prefix": "~/Agent", "node": "mac"}, headers=auth)
    assert res.status_code == 200, res.text
    assert res.json() == {"folders": ["/Users/me/AgentProject"]}
    assert calls == [("mac", "~/Agent")]


def test_node_source_list_folders_returns_empty_on_outdated_node() -> None:
    from types import SimpleNamespace

    from muxtower.nodes.source import NodeOutdated, NodeSource

    source = NodeSource.__new__(NodeSource)

    def raise_outdated(name: str, method: str, params: dict[str, object], timeout: float = 0) -> object:
        raise NodeOutdated(name)

    source.call = raise_outdated  # type: ignore[method-assign]
    source.nodes = SimpleNamespace()  # type: ignore[assignment]
    assert source.list_folders("old-mac", "~/proj") == []
