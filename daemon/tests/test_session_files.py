"""Local files linked from a conversation (`sessions/files.py`, `file_reading.py`, `file_routes.py`,
`nodes/file.py`): only paths linked in the session's conversation, regular files only, at most 25 MB, safe
download headers, across local and remote node sessions (Claude Code and Codex transcripts)."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from muxtower.errors import Invalid, Unavailable
from muxtower.nodes.api import NodeApi
from muxtower.nodes.protocol import METHOD_SINCE, METHODS, PROTOCOL
from muxtower.nodes.shared import READ_BYTES
from muxtower.sessions.files import MAX_BYTES, linked_files, local_link_path
from tests.media_fakes import phone, said, session_app, text, tool_result, tool_use

MB = 1024 * 1024


@pytest.fixture
def where(tmp_path: Path) -> tuple[Path, Path]:
    home, work = tmp_path / "home", tmp_path / "work"
    (work / "docs").mkdir(parents=True)
    (home / "notes").mkdir(parents=True)
    return home, work


def _served(  # type: ignore[no-untyped-def]
    tmp_path: Path, home: Path, work: Path, transcript: str, name: str = "box", command: str = "claude"
):
    app = session_app(tmp_path, transcript, work, name=name, command=command)
    app.state.directory.home = home
    client = phone(app)
    (listed,) = client.get("/v1/sessions").json()
    return app, client, listed["id"]


def test_local_link_path_and_linked_files_normalize_and_filter() -> None:
    assert local_link_path("file:///srv/docs/plan.md") == "/srv/docs/plan.md"
    assert local_link_path("file:///srv/docs/plan.md#L10-L20") == "/srv/docs/plan.md"
    assert local_link_path("file:///srv/my%20doc%20%E4%B8%AD%E6%96%87.md?v=1#top") == "/srv/my doc 中文.md"
    assert local_link_path("~/notes/todo.md#section") == "~/notes/todo.md"
    assert local_link_path("docs/guide.md") == "docs/guide.md"
    assert local_link_path("<file:///srv/with spaces.md>") == "/srv/with spaces.md"
    assert local_link_path("https://example.com/a.md") is None
    assert local_link_path("http://example.com/a.md") is None
    assert local_link_path("mailto:user@example.com") is None
    assert local_link_path("javascript:alert(1)") is None
    assert local_link_path("#heading") is None
    assert local_link_path("//example.com/a.md") is None

    reply = (
        'See [plan](file:///srv/plan.md#L1-L5), [spaced](<docs/my doc.md> "doc"), '
        "[paren](docs/a_(1).md), [nested [1]](~/notes/b.md), "
        "![shot](file:///srv/shot.png), [web](https://example.com/x.md), [top](#top)."
    )
    assert linked_files(reply) == ["/srv/plan.md", "docs/my doc.md", "docs/a_(1).md", "~/notes/b.md"]


def test_linked_markdown_and_text_files_are_served_with_safe_headers(tmp_path: Path, where: tuple[Path, Path]) -> None:
    home, work = where
    (work / "docs" / "plan.md").write_text("# Plan\n\n- step 1\n", encoding="utf-8")
    (work / "docs" / "my report.md").write_text("# Report\n", encoding="utf-8")
    (home / "notes" / "中文.md").write_text("你好世界\n", encoding="utf-8")
    (work / "empty.txt").write_bytes(b"")
    abs_file = tmp_path / "summary.py"
    abs_file.write_text("print('ok')\n", encoding="utf-8")

    reply = (
        f"Artifacts:\n"
        f"- [plan.md](docs/plan.md)\n"
        f"- [report](file://{work}/docs/my%20report.md#L1-L2)\n"
        f"- [notes](~/notes/%E4%B8%AD%E6%96%87.md)\n"
        f"- [summary.py](file://{abs_file}#L1)\n"
        f"- [empty](empty.txt)\n"
    )
    _, client, sid = _served(tmp_path, home, work, said("user", text("write it")) + said("assistant", text(reply)))

    cases = [
        ("docs/plan.md", b"# Plan\n\n- step 1\n", "plan.md"),
        (f"file://{work}/docs/my%20report.md#L1-L2", b"# Report\n", "my%20report.md"),
        (f"{work}/docs/my report.md", b"# Report\n", "my%20report.md"),
        ("~/notes/中文.md", "你好世界\n".encode(), "%E4%B8%AD%E6%96%87.md"),
        (str(abs_file), b"print('ok')\n", "summary.py"),
        ("empty.txt", b"", "empty.txt"),
    ]
    for query_path, expected, encoded_name in cases:
        got = client.get(f"/v1/sessions/{sid}/file", params={"path": query_path})
        assert got.status_code == 200, (query_path, got.status_code, got.text)
        assert got.content == expected
        assert got.headers["content-type"] == "application/octet-stream"
        assert got.headers["content-disposition"] == f"attachment; filename*=UTF-8''{encoded_name}"
        assert got.headers["x-content-type-options"] == "nosniff"
        assert got.headers["content-security-policy"] == "sandbox; default-src 'none'"
        assert got.headers["cache-control"] == "private, no-store"


def test_unlinked_files_and_unauthorized_requests_are_refused(tmp_path: Path, where: tuple[Path, Path]) -> None:
    home, work = where
    (work / "docs" / "plan.md").write_text("# Plan\n")
    (work / "docs" / "secret.md").write_text("TOP SECRET\n")
    transcript = (
        said("user", text("go"))
        + said("assistant", tool_use("t1", "Write", {"file_path": str(work / "docs" / "secret.md")}))
        + said("user", tool_result("t1", text("written")))
        + said("assistant", text("Done: [plan.md](docs/plan.md)"))
    )
    app, client, sid = _served(tmp_path, home, work, transcript)
    assert TestClient(app).get(f"/v1/sessions/{sid}/file", params={"path": "docs/plan.md"}).status_code == 401
    assert client.get(f"/v1/sessions/{sid}/file", params={"path": "docs/secret.md"}).status_code == 404
    assert client.get(f"/v1/sessions/{sid}/file", params={"path": "/etc/passwd"}).status_code == 404
    assert client.get(f"/v1/sessions/{sid}/file", params={"path": "https://example.com/a.md"}).status_code == 404


def test_only_regular_files_and_size_or_missing_errors(tmp_path: Path, where: tuple[Path, Path]) -> None:
    home, work = where
    os.mkfifo(work / "pipe")
    (work / "docs" / "real.md").write_text("hello")
    (work / "docs" / "gone.md").write_text("bye")
    with open(work / "docs" / "huge.md", "wb") as f:
        f.truncate(MAX_BYTES + 16)
        f.seek(MAX_BYTES)
        f.write(b"0123456789abcdef")
    links = {
        "fifo.md": work / "pipe",
        "dir.md": work / "docs",
        "null.md": Path("/dev/null"),
        "ok.md": work / "docs" / "real.md",
    }
    for name, target in links.items():
        (work / name).symlink_to(target)
    reply = " ".join(f"[{name}](./{name})" for name in links) + " [gone](docs/gone.md) [huge](docs/huge.md)"
    _, client, sid = _served(tmp_path, home, work, said("assistant", text(reply)))
    (work / "docs" / "gone.md").unlink()

    statuses = {n: client.get(f"/v1/sessions/{sid}/file", params={"path": f"./{n}"}).status_code for n in links}
    assert statuses == {"fifo.md": 400, "dir.md": 400, "null.md": 400, "ok.md": 200}
    assert client.get(f"/v1/sessions/{sid}/file", params={"path": "docs/gone.md"}).status_code == 410

    too_large = client.get(f"/v1/sessions/{sid}/file", params={"path": "docs/huge.md"})
    assert too_large.status_code == 413
    assert too_large.json() == {"detail": "larger than 25 MB", "size": MAX_BYTES + 16, "max_bytes": MAX_BYTES}

    downloaded = client.get(f"/v1/sessions/{sid}/file", params={"path": "docs/huge.md", "download": "true"})
    assert downloaded.status_code == 200
    assert downloaded.headers["content-length"] == str(MAX_BYTES + 16)
    assert downloaded.headers["content-disposition"] == "attachment; filename*=UTF-8''huge.md"
    assert downloaded.headers["content-type"] == "application/octet-stream"
    assert len(downloaded.content) == MAX_BYTES + 16
    assert downloaded.content[-16:] == b"0123456789abcdef"


def test_codex_rollout_transcript_linked_file_is_served(tmp_path: Path, where: tuple[Path, Path]) -> None:
    home, work = where
    (work / "docs" / "codex-plan.md").write_text("# Codex Plan\n", encoding="utf-8")
    rollout = (
        json.dumps(
            {
                "timestamp": "2026-01-01T00:00:00Z",
                "type": "event_msg",
                "payload": {
                    "type": "agent_message",
                    "message": f"See [codex-plan.md](file://{work}/docs/codex-plan.md#L1).",
                },
            }
        )
        + "\n"
    )
    _, client, sid = _served(tmp_path, home, work, rollout, name="rollout-2026-01-01-abc", command="codex")
    got = client.get(f"/v1/sessions/{sid}/file", params={"path": f"{work}/docs/codex-plan.md"})
    assert got.status_code == 200
    assert got.content == b"# Codex Plan\n"


def test_antigravity_transcript_linked_artifact_and_thinking_link_are_served(
    tmp_path: Path, where: tuple[Path, Path]
) -> None:
    home, work = where
    (work / "docs" / "artifact.md").write_text("# Antigravity Artifact\n", encoding="utf-8")
    (work / "docs" / "scratch.md").write_text("thinking note\n", encoding="utf-8")
    transcript = (
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-01-01T00:00:00Z",
                "thinking": f"Checking [scratch.md](file://{work}/docs/scratch.md).",
                "content": f"Created [artifact.md](file://{work}/docs/artifact.md#L1-L3).",
            }
        )
        + "\n"
    )
    _, client, sid = _served(tmp_path, home, work, transcript, name="transcript", command="agy")
    got = client.get(f"/v1/sessions/{sid}/file", params={"path": f"{work}/docs/artifact.md"})
    assert got.status_code == 200
    assert got.content == b"# Antigravity Artifact\n"
    got_thinking = client.get(f"/v1/sessions/{sid}/file", params={"path": f"{work}/docs/scratch.md"})
    assert got_thinking.status_code == 200
    assert got_thinking.content == b"thinking note\n"


def test_a_file_linked_earlier_in_transcript_is_still_served(
    tmp_path: Path, where: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    home, work = where
    (work / "docs" / "old note.md").write_text("# Old Note\n", encoding="utf-8")
    transcript = said("assistant", text(f"Early: [old](file://{work}/docs/old%20note.md#L1)")) + said(
        "assistant", text("Later reply without links")
    )
    app, client, sid = _served(tmp_path, home, work, transcript)
    # Simulate the in-memory conversation window returning only the latest reply.
    monkeypatch.setattr(app.state.directory, "conversation", lambda *a, **kw: SimpleNamespace(items=[]))
    got = client.get(f"/v1/sessions/{sid}/file", params={"path": f"{work}/docs/old note.md"})
    assert got.status_code == 200
    assert got.content == b"# Old Note\n"


def test_a_nodes_linked_file_is_pulled_over_the_link_in_small_pieces(
    tmp_path: Path, where: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    home, work = where
    big_md = ("# Heading\n" + "line of markdown content\n" * 1000).encode("utf-8")
    while len(big_md) < 2 * MB + 12345:
        big_md += big_md
    big_md = big_md[: 2 * MB + 12345]
    (work / "docs" / "big.md").write_bytes(big_md)
    with open(work / "docs" / "oversized.bin", "wb") as f:
        f.truncate(MAX_BYTES + 8)
        f.seek(MAX_BYTES)
        f.write(b"END-DATA")
    transcript = said(
        "assistant",
        text(
            f"Generated [big.md](file://{work}/docs/big.md#L1-L10) and "
            f"[oversized.bin](file://{work}/docs/oversized.bin)."
        ),
    )

    node_root = tmp_path / "node"
    node_root.mkdir()
    node = session_app(node_root, transcript, work)
    node.state.directory.home = home
    (node_listed,) = phone(node).get("/v1/sessions").json()
    node_sid = node_listed["id"]
    api = NodeApi(node.state.directory, None, None, None, node.state.audit, None)  # type: ignore[arg-type]
    assert "file" in METHODS and METHOD_SINCE["file"] <= PROTOCOL

    frames: list[int] = []
    down = False

    def file_step(session_id: str, params: dict[str, Any]) -> Any:
        if down:
            raise Unavailable("the link is down")
        answer = api.handle("file", {"session_id": node_sid, **params})
        frames.append(len(json.dumps(answer)))
        return answer

    hub_root, hub_work = tmp_path / "hub", tmp_path / "hub-work"
    hub_root.mkdir()
    hub_work.mkdir()
    hub = session_app(hub_root, "", hub_work)
    directory = hub.state.directory
    monkeypatch.setattr(directory, "_on_node", lambda session_id: session_id == "worker~s1")
    session = SimpleNamespace(id="worker~s1", node="worker", offline=False, archived_at=None)
    monkeypatch.setattr(directory, "get", lambda session_id: session)
    monkeypatch.setattr(directory.nodes, "file_step", file_step)
    client = phone(hub)

    url = "/v1/sessions/worker~s1/file"
    got = client.get(url, params={"path": f"{work}/docs/big.md"})
    assert got.status_code == 200 and got.content == big_md
    assert got.headers["content-disposition"] == "attachment; filename*=UTF-8''big.md"
    assert len(frames) > 3 and max(frames) < MB
    assert READ_BYTES < MB

    oversized_preview = client.get(url, params={"path": f"{work}/docs/oversized.bin"})
    assert oversized_preview.status_code == 413
    assert oversized_preview.json() == {"detail": "larger than 25 MB", "size": MAX_BYTES + 8, "max_bytes": MAX_BYTES}
    frames.clear()
    oversized_dl = client.get(url, params={"path": f"{work}/docs/oversized.bin", "download": "true"})
    assert oversized_dl.status_code == 200
    assert len(oversized_dl.content) == MAX_BYTES + 8
    assert oversized_dl.content[-8:] == b"END-DATA"
    assert len(frames) > 50 and max(frames) < MB

    session.offline = True
    assert client.get(url, params={"path": f"{work}/docs/big.md"}).status_code == 409
    session.offline, down = False, True
    assert client.get(url, params={"path": f"{work}/docs/big.md"}).status_code == 409


def test_an_older_node_without_file_method_answers_not_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub_root, hub_work = tmp_path / "hub", tmp_path / "hub-work"
    hub_root.mkdir()
    hub_work.mkdir()
    hub = session_app(hub_root, "", hub_work)
    directory = hub.state.directory
    monkeypatch.setattr(directory, "_on_node", lambda session_id: True)
    monkeypatch.setattr(directory, "get", lambda session_id: SimpleNamespace(id=session_id, node="old", offline=False))

    def old(session_id: str, params: dict[str, Any]) -> Any:
        raise Invalid("unknown method file")

    monkeypatch.setattr(directory.nodes, "file_step", old)
    got = phone(hub).get("/v1/sessions/old~s1/file", params={"path": "docs/plan.md"})
    assert got.status_code == 404
