"""Inline media (contract): what an item says it shows, and the routes the app fetches each one from."""

import dataclasses
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.config import load_settings
from muxtower.errors import Gone, NotFound, NotMedia, status_of
from muxtower.nodes.protocol import error_of
from muxtower.nodes.protocol import status_of as link_status
from muxtower.sessions.models import ConversationItem, ConversationItemKind, MediaKind, MediaRef, MediaSource
from muxtower.sessions.monitor import Monitor
from tests.fakes import FakeTmux
from tests.test_linking import FakeProcesses
from tests.test_transcripts import line

PNG = b"\x89PNG\r\n\x1a\nmade up"


def test_an_item_lists_its_media_as_references_never_bytes() -> None:
    item = ConversationItem(seq=1, kind=ConversationItemKind.REPLY, text="see /srv/shots/a.png")
    assert item.media == [MediaRef(source=MediaSource.FILE, kind=MediaKind.IMAGE, path="/srv/shots/a.png")]
    inline = MediaRef(source=MediaSource.INLINE, kind=MediaKind.IMAGE, index=0, media_type="image/png")
    sent = ConversationItem(seq=2, kind=ConversationItemKind.TOOL, tool_name="Read", media=[inline])
    assert sent.model_dump(mode="json")["media"] == [
        {"source": "inline", "kind": "image", "path": None, "inline_id": None, "index": 0, "media_type": "image/png"}
    ]


def test_gone_and_not_media_have_their_statuses_here_and_over_the_link() -> None:
    assert (status_of(Gone()), status_of(NotMedia())) == (410, 415)
    assert (link_status(Gone()), link_status(NotMedia())) == (410, 415)
    assert isinstance(error_of(410, "gone"), Gone) and isinstance(error_of(415, "no"), NotMedia)


def test_the_media_routes_serve_only_what_the_conversation_shows(tmp_path: Path) -> None:
    shot = tmp_path / "shot.png"
    shot.write_bytes(PNG)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(line("user", "show me") + line("assistant", f"Here it is: {shot}"))
    tmux = FakeTmux()
    pane = tmux.add_pane("default", "work", "claude")
    pane.info = dataclasses.replace(pane.info, pid=4242)
    settings = load_settings(
        config_file=tmp_path / "none.toml", env={},
        overrides={"state_dir": tmp_path / "s", "config_dir": tmp_path / "c", "serve_ui": False},
    )  # fmt: skip
    app = create_app(settings, tmux=tmux, run_loops=False)
    Monitor(app.state.sessions, FakeProcesses({}, {4242: str(transcript)})).tick()
    _, token = app.state.tokens.create("phone")
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    (listed,) = client.get("/v1/sessions").json()
    sid = listed["id"]
    items = client.get(f"/v1/sessions/{sid}/conversation").json()["items"]
    assert items[-1]["media"] == [
        {"source": "file", "kind": "image", "path": str(shot), "inline_id": None, "index": None, "media_type": None}
    ]

    got = client.get(f"/v1/sessions/{sid}/media", params={"path": str(shot)})
    assert got.status_code == 200 and got.content == PNG and got.headers["content-type"] == "image/png"
    assert got.headers["content-security-policy"] == "sandbox; default-src 'none'"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert client.get(f"/v1/sessions/{sid}/media", params={"path": "/etc/passwd"}).status_code == 404
    assert client.get(f"/v1/sessions/{sid}/items/{items[-1]['seq']}/media/0").status_code == 404
    assert TestClient(app).get(f"/v1/sessions/{sid}/media", params={"path": str(shot)}).status_code == 401


def test_which_paths_an_item_shows() -> None:
    from muxtower.sessions.images import shown_images, shown_media

    reply = (
        "截图在/srv/截图/a.png，对比 (/srv/b.webp) 和 `/srv/b.webp`; ~/c.png, x/d.png, ./e.mp4, bare.png, /e.png.bak, "
        "https://example.test/y/z.png ![shot](out.webm) ![local](file:///srv/f.png) [link](file:///srv/g.jpg) "
        "![web](https://example.test/c.png) ![d](data:image/png;base64,AA.png)"
    )
    assert shown_media("reply", None, reply) == [
        "/srv/截图/a.png", "/srv/b.webp", "~/c.png", "x/d.png", "./e.mp4", "out.webm", "/srv/f.png", "/srv/g.jpg",
    ]  # fmt: skip
    assert shown_images("reply", None, reply) == [
        "/srv/截图/a.png", "/srv/b.webp", "/srv/f.png", "/srv/g.jpg",
    ]  # older apps: as before  # fmt: skip
    assert shown_media("prompt", None, "see shots/k.avif") == ["shots/k.avif"]
    assert shown_media("tool", "Read", "~/shots/k.png") == ["~/shots/k.png"]
    assert shown_media("tool", "read_file", "/srv/shots/k.png") == ["/srv/shots/k.png"]
    for tool, written in (("Bash", "cp ~/a.png out/b.png"), ("Write", "/srv/out/b.png"), ("Edit", "./c.png")):
        assert shown_media("tool", tool, written) == []  # a tool's input is not a picture to look at
    assert shown_media("approval", None, "/srv/a.png") == []


def test_a_remote_control_sessions_inline_image_is_read_again_from_its_log() -> None:
    import base64

    from muxtower.claude_conversation import SLOTS, RawEvent
    from muxtower.sources.remote_control.service import RemoteControlSource
    from tests.rc_fakes import FakeRemoteControl

    port = FakeRemoteControl()
    data = base64.b64encode(PNG).decode()
    port.events["rc1"] = [
        RawEvent(seq=7, created_at=None, source="worker", payload={"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "mcp__browser__screenshot", "input": {}}]}}),
        RawEvent(seq=9, created_at=None, source="client", payload={"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}]}]}}),
    ]  # fmt: skip
    source = RemoteControlSource(port, {})
    assert source.inline("rc1", 7 * SLOTS, 0) == data
    with pytest.raises(NotFound):
        source.inline("rc1", 7 * SLOTS, 1)


def test_user_sent_images_show_on_prompts_across_claude_and_codex() -> None:
    import base64
    import json

    from muxtower.agents.codex.rollout import RolloutBuilder
    from muxtower.claude_conversation import SLOTS, ConversationBuilder, RawEvent
    from muxtower.sources.codex.items import ThreadItems

    data = base64.b64encode(PNG).decode()
    data_url = f"data:image/png;base64,{data}"

    # Claude Code: user prompt with inline image + text, and image-only prompt.
    claude = ConversationBuilder()
    claude.feed(
        [
            RawEvent(
                seq=2,
                created_at=None,
                source="worker",
                payload={
                    "type": "user",
                    "message": {
                        "content": [
                            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}},
                            {"type": "text", "text": "Look at this"},
                        ]
                    },
                },
            ),
            RawEvent(
                seq=3,
                created_at=None,
                source="worker",
                payload={
                    "type": "user",
                    "message": {
                        "content": [
                            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}},
                        ]
                    },
                },
            ),
        ]
    )
    items = claude.after(0, 10)
    assert [(i.kind, i.text, len(i.media)) for i in items] == [
        (ConversationItemKind.PROMPT, "Look at this", 1),
        (ConversationItemKind.PROMPT, None, 1),
    ]
    assert items[0].media[0] == MediaRef(
        source=MediaSource.INLINE, kind=MediaKind.IMAGE, index=0, media_type="image/png"
    )

    # Inline image lookup for a Claude Code user prompt by seq.
    finder = ConversationBuilder()
    finder.inline_for = 2 * SLOTS
    finder.feed(
        [
            RawEvent(
                seq=2,
                created_at=None,
                source="worker",
                payload={
                    "type": "user",
                    "message": {
                        "content": [
                            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}
                        ]
                    },
                },
            )
        ]
    )
    assert finder.inline_found == [("image/png", data)]

    # Codex rollout: user_message with local_images + data URLs, and 0.164+ UserMessage with local_image.
    codex = RolloutBuilder()
    lines = [
        json.dumps(
            {
                "type": "event_msg",
                "payload": {
                    "type": "user_message",
                    "message": "Check",
                    "local_images": ["/srv/a.png"],
                    "images": [data_url],
                },
            }
        ).encode(),
        json.dumps(
            {
                "type": "event_msg",
                "payload": {
                    "type": "item_completed",
                    "item": {"type": "UserMessage", "content": [{"type": "local_image", "path": "/srv/b.png"}]},
                },
            }
        ).encode(),
    ]
    c_items = codex.feed_lines(lines)
    assert [(i.kind, i.text) for i in c_items] == [
        (ConversationItemKind.PROMPT, "Check"),
        (ConversationItemKind.PROMPT, None),
    ]
    assert [m.source for m in c_items[0].media] == [MediaSource.FILE, MediaSource.INLINE]
    assert c_items[0].media[0].path == "/srv/a.png"
    assert c_items[1].media == [MediaRef(source=MediaSource.FILE, kind=MediaKind.IMAGE, path="/srv/b.png")]

    # Codex app-server: userMessage with localImage.
    thread = ThreadItems()
    u = thread.item(
        {"type": "userMessage", "id": "u1", "content": [{"type": "localImage", "path": "/srv/c.png"}]}, True
    )
    assert u is not None and u.kind == ConversationItemKind.PROMPT and u.text is None
    assert u.media == [MediaRef(source=MediaSource.FILE, kind=MediaKind.IMAGE, path="/srv/c.png")]


def test_distinct_path_spellings_are_preserved_and_exact_repeats_are_deduplicated() -> None:
    import json

    from muxtower.agents.agy import AgyTranscript
    from muxtower.sessions.images import shown_media
    from muxtower.sessions.inline import with_inline

    reply = "Updated docs/slides/slide_01.png -> /home/dev/proj/docs/slides/slide_01.png and ./out/a.png vs out/a.png"
    # Access is granted per written path. A suffix match cannot establish that two files are identical.
    assert shown_media("reply", None, reply + " ./out/a.png") == [
        "docs/slides/slide_01.png",
        "/home/dev/proj/docs/slides/slide_01.png",
        "./out/a.png",
        "out/a.png",
    ]

    tool = ConversationItem(seq=5, kind=ConversationItemKind.TOOL, tool_name="Read", text="/srv/shot.png")
    assert [m.source for m in tool.media] == [MediaSource.FILE]
    updated = with_inline(tool, [("image/png", "AAAA")])
    assert [(m.source, m.index) for m in updated.media] == [(MediaSource.INLINE, 0)]

    # Antigravity USER_INPUT with file:/// media URI matching the path in text does not duplicate.
    ag = AgyTranscript()
    ag.feed_lines(
        [
            json.dumps(
                {
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "content": "<USER_REQUEST>Check /srv/upload.png</USER_REQUEST>",
                    "media": [{"uri": "file:///srv/upload.png"}],
                }
            ).encode()
        ]
    )
    (ag_prompt,) = ag.after(0, 10)
    assert [m.path for m in ag_prompt.media] == ["/srv/upload.png"]
