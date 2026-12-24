"""Inline rollout images must resolve to the item shown, even when only the tail was read."""

import base64
import dataclasses
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.agents.codex.rollout import RolloutBuilder
from muxtower.errors import Invalid, NotFound
from muxtower.nodes.media import media_step, node_read, node_stat
from muxtower.sessions import media_reading, transcript_reads
from muxtower.sessions.media import decoded
from muxtower.sessions.media_reading import MediaAsk
from muxtower.sessions.models import ConversationItem
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.transcripts import FIRST_ITEMS, TAILS, Transcripts
from tests.fakes import FakeTmux
from tests.media_fakes import PNG, image_block, phone
from tests.test_codex import item, rec
from tests.test_linking import FakeProcesses


def prompt(data: bytes) -> str:
    url = "data:image/png;base64," + base64.b64encode(data).decode()
    return item("UserMessage", content=[{"type": "image", "image_url": url}])


def follow(app: FastAPI, tmux: FakeTmux, path: Path) -> tuple[TestClient, str]:
    pane = tmux.add_pane("default", "work", "codex")
    pane.info = dataclasses.replace(pane.info, pid=4242)
    Monitor(app.state.sessions, FakeProcesses({}, {4242: str(path)})).tick()
    client = phone(app)
    (session,) = client.get("/v1/sessions").json()
    return client, f"/v1/sessions/{session['id']}"


@pytest.mark.parametrize("collision", [False, True])
def test_inline_from_tail(app: FastAPI, tmux: FakeTmux, tmp_path: Path, collision: bool) -> None:
    path = tmp_path / "rollout-test.jsonl"
    first = prompt(PNG + b"old") if collision else "{}\n"
    padding = '"' + "x" * TAILS[0] + '"\n'
    rows = item("AgentMessage", content=[{"text": "reply"}]) * FIRST_ITEMS
    path.write_text(first + padding + prompt(PNG + b"new") + rows)
    client, url = follow(app, tmux, path)
    resp = client.get(f"{url}/conversation", params={"limit": 200})
    assert resp.status_code == 200, resp.text[:200]
    shown = resp.json()["items"]
    assert len(shown) == FIRST_ITEMS + 1 and shown[0]["seq"] == 3  # its line, though read from the tail

    def image(ref: dict[str, str], seq: int) -> str:
        return f"{url}/items/{seq}/media/0/identified/{ref['inline_id']}"

    tail = image(shown[0]["media"][0], 3)
    got = client.get(tail)
    assert got.status_code == 200
    assert got.content == PNG + b"new"
    assert client.get(f"{url}/items/1/media/0").status_code == 404
    assert client.get(tail.replace("/items/3/", "/items/4/")).status_code == 404
    assert client.get(tail + "a").status_code == 404
    assert client.get(tail, headers={"Range": "bytes=0-3"}).content == PNG[:4]
    window = client.get(f"{url}/conversation", params={"around": 1, "limit": 200}).json()["items"]
    if collision:
        assert window[0]["seq"] == 1
        early = image(window[0]["media"][0], 1)
        assert early != tail and client.get(early).content == PNG + b"old"
        assert client.get(tail).content == PNG + b"new"
    absolute = next(i for i in window if i["seq"] == 3)
    assert client.get(image(absolute["media"][0], 3)).content == PNG + b"new"
    assert client.get(f"{url}/items/1/media/0").status_code == 404
    path.write_text(first + padding + prompt(PNG + b"alt") + rows)
    assert client.get(tail).status_code == 404
    fresh = client.get(f"{url}/conversation", params={"limit": 200}).json()["items"][0]
    assert client.get(image(fresh["media"][0], 3)).content == PNG + b"alt"
    path.write_text(first)
    assert client.get(tail).status_code == 404


def test_append_during_resolution_and_between_node_chunks(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "rollout-active.jsonl"
    picture = PNG + bytes(range(256)) * 3000
    path.write_text(prompt(picture))
    client, url = follow(app, tmux, path)
    ref = client.get(url + "/conversation").json()["items"][0]["media"][0]
    sid = url.split("/")[-1]
    ask = MediaAsk(seq=1, index=0, inline_id=ref["inline_id"])
    directory = app.state.directory
    calls = []

    def append() -> None:
        with path.open("a") as stream:
            stream.write(item("AgentMessage", content=[{"text": "working"}]))

    def relay(session_id: str, params: dict[str, Any]) -> Any:
        assert params["inline_id"] == ask.inline_id and session_id == sid
        calls.append(params["step"])
        return media_step(directory, session_id, params)

    node = Mock(media_step=relay)
    original = RolloutBuilder.feed_lines

    def active(self: RolloutBuilder, lines: list[bytes]) -> list[ConversationItem]:
        append()
        return original(self, lines)

    monkeypatch.setattr(RolloutBuilder, "feed_lines", active)
    with patch.object(media_reading, "decoded", wraps=decoded) as decode:
        assert node_stat(node, sid, ask).size == len(picture)
        data = bytearray()
        while len(data) < len(picture):
            append()
            piece = node_read(node, sid, ask, len(data), 100_000)
            assert piece
            data.extend(piece)
        assert data == picture and decode.call_count == 1
    assert calls == ["identified-stat"] + ["identified-read"] * 8
    old = Mock()
    old.media_step.side_effect = Invalid("unknown media step")
    with pytest.raises(NotFound):
        node_stat(old, sid, ask)
    old.media_step.assert_called_once()
    with pytest.raises(Invalid):
        media_step(directory, sid, {"step": "identified-stat", "seq": 1, "index": 0})
    replacement = tmp_path / "different"
    replacement.write_text(prompt(PNG + b"different"))
    replacement.replace(path)
    with pytest.raises(NotFound):
        node_stat(node, sid, ask)


def test_delayed_call_after_partial_line_restart_and_rewrite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "rollout-appended.jsonl"
    name = str(path)
    call = rec("response_item", type="function_call", name="inspect", call_id="one", arguments="{}")

    def result(cid: str) -> str:
        return rec(
            "response_item",
            type="function_call_output",
            call_id=cid,
            output=[image_block(PNG + b"left"), image_block(PNG + b"right")],
        )

    path.write_text("{}\r\n" + call[:20])
    reader = Transcripts()
    assert reader.conversation("s", name, 0, 10, None).items == []
    with path.open("a") as f:
        f.write(call[20:] + result("unrelated") + result("one")[:-1])
    (pending,) = reader.poll({"s": name})["s"]
    assert pending.seq == 2 and not pending.media
    with path.open("a") as f:
        f.write("\n")
    (tool,) = reader.poll({"s": name})["s"]
    left, right = (m.inline_id for m in tool.media)
    assert left and right and left != right
    with path.open("a") as f:
        f.write("x" * TAILS[0] + "\n")
    fresh = Transcripts()
    with pytest.raises(NotFound):
        fresh.inline(name, 2, 0, None)
    assert base64.b64decode(fresh.inline(name, 2, 1, None, right)) == PNG + b"right"
    expanded = fresh.conversation("s", name, 0, 10, None).items[0]
    assert expanded.media == tool.media
    for seq, index, key, token in [
        (2, 1, None, left),
        (2, 0, "claude-jsonl", left),
        (3, 0, None, left),
        (2, 0, None, left.replace("v1.4.", "v1.5.")),
    ]:
        with pytest.raises(NotFound):
            fresh.inline(name, seq, index, key, token)
    with monkeypatch.context() as mp:
        mp.setattr(transcript_reads, "INLINE_LINES", 1)
        with pytest.raises(NotFound):
            fresh.inline(name, 2, 0, None, left)
    with monkeypatch.context() as mp:
        mp.setattr(transcript_reads, "INLINE_BYTES", 10)
        with pytest.raises(NotFound):
            fresh.inline(name, 2, 0, None, left)
    path.write_text("{}\r\n" + call.replace("inspect", "another") + result("one"))
    with pytest.raises(NotFound):
        fresh.inline(name, 2, 0, None, left)
    path.write_text(
        "{}\r\n"
        + call
        + result("one").replace(base64.b64encode(PNG + b"left").decode(), base64.b64encode(PNG + b"gone").decode())
    )
    with pytest.raises(NotFound):
        fresh.inline(name, 2, 0, None, left)


def test_only_live_calls_retain_origins() -> None:
    builder = RolloutBuilder()
    builder.byte_offset = 0
    ignored = rec("unrelated", type="function_call").encode()
    call = rec("response_item", type="function_call", name="inspect", call_id="one").encode()
    builder.feed_lines([ignored] * 3000)
    assert not builder.origins
    builder.feed_lines([call] * 3000)
    assert len(builder.origins) == len(builder.items) == 2000


def test_old_client_and_helper_boundaries(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    path = tmp_path / "rollout-client.jsonl"
    path.write_text(prompt(PNG))
    client, url = follow(app, tmux, path)
    bare = url + "/items/1/media/0"
    assert client.get(bare).content == PNG
    ref = client.get(url + "/conversation").json()["items"][0]["media"][0]
    full = bare + "/identified/" + ref.pop("inline_id")
    assert TestClient(app).get(full).status_code == 401
    with path.open("a") as stream:
        stream.write(" " * TAILS[0] + "\n")
    assert client.get(bare).status_code == 404
    assert client.get(full).content == PNG
    meta = rec("session_meta", source={"subagent": {}})
    path.write_text(meta + prompt(PNG))
    forged = RolloutBuilder()
    forged.byte_offset = len(meta)
    (image,) = forged.feed_lines([prompt(PNG).rstrip().encode()])
    assert client.get(bare + "/identified/" + str(image.media[0].inline_id)).status_code == 404
