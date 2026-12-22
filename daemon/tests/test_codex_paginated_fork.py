"""Codex 0.179+ paginated forks reference an immutable byte prefix of their parent rollout via
`session_meta.history_base`. Conversations, tail reads, inline images, file authorizations and
search indexing must all follow that chain cleanly and safely."""

import base64
import sqlite3
from pathlib import Path

import pytest

from muxtower.errors import NotFound
from muxtower.search.index import SearchIndex
from muxtower.search.indexer import Target
from muxtower.search.whole import WholeFiles
from muxtower.sessions.transcripts import FIRST_ITEMS, TAILS, Transcripts
from tests.media_fakes import PNG
from tests.test_codex import item, rec

ROOT_ID = "01a290fc-4e51-7490-9aa2-a3f12217ec84"
MID_ID = "01a29426-981c-7d40-85df-5ab13d0df64a"
LEAF_ID = "01a29a28-5614-7a50-9337-c8e4d43177b0"
SIDE_ID = "01a29b00-0000-7000-8000-000000000001"


def _meta(
    thread_id: str,
    *,
    base: tuple[str, int] | None = None,
    **extra: object,
) -> str:
    payload: dict[str, object] = {
        "id": thread_id,
        "cwd": "/srv/proj",
        "originator": "codex-tui",
        "cli_version": "0.179.0",
        "history_mode": "paginated",
        **extra,
    }
    if base is not None:
        parent_id, end_byte_offset = base
        payload["forked_from_id"] = parent_id
        payload["history_base"] = {
            "thread_id": parent_id,
            "end_ordinal_exclusive": 10,
            "end_byte_offset": end_byte_offset,
        }
    return rec("session_meta", **payload)


def _user(text: str) -> str:
    return item("UserMessage", content=[{"type": "text", "text": text, "text_elements": []}])


def _reply(text: str) -> str:
    return item("AgentMessage", phase="final_answer", content=[{"type": "Text", "text": text}])


def _image_prompt(data: bytes) -> str:
    url = "data:image/png;base64," + base64.b64encode(data).decode()
    return item("UserMessage", content=[{"type": "image", "image_url": url}])


def _make_home(tmp_path: Path) -> tuple[Path, Path, Path]:
    home = tmp_path / ".codex"
    d1 = home / "sessions" / "2026" / "12" / "19"
    d2 = home / "sessions" / "2026" / "12" / "21"
    d1.mkdir(parents=True)
    d2.mkdir(parents=True)
    return home, d1, d2


def _index_threads(home: Path, rows: list[tuple[str, str]]) -> None:
    with sqlite3.connect(home / "state_5.sqlite") as db:
        db.execute("CREATE TABLE IF NOT EXISTS threads (id TEXT PRIMARY KEY, rollout_path TEXT)")
        db.executemany("INSERT OR REPLACE INTO threads VALUES (?, ?)", rows)


@pytest.mark.parametrize("with_db", [True, False])
def test_paginated_fork_reads_parent_prefix_stops_at_fork_point_and_follows_child_appends(
    tmp_path: Path, with_db: bool
) -> None:
    home, d1, d2 = _make_home(tmp_path)
    parent = d1 / f"rollout-2026-12-19T17-06-23-{ROOT_ID}.jsonl"
    prefix_text = _meta(ROOT_ID) + _user("检查“中文”与 emoji 🛠️ 上下文") + _reply("父会话在分叉点之前的回复。")
    end_offset = len(prefix_text.encode("utf-8"))
    parent.write_text(prefix_text + _user("分叉之后父会话的新消息") + _reply("绝不能出现在子会话里"))

    child = d2 / f"rollout-2026-12-21T11-51-04-{LEAF_ID}.jsonl"
    child.write_text(
        _meta(LEAF_ID, base=(ROOT_ID, end_offset)) + rec("event_msg", type="turn_aborted", reason="interrupted")
    )

    if with_db:
        _index_threads(home, [(ROOT_ID, str(parent)), (LEAF_ID, str(child))])

    reader = Transcripts()
    conv = reader.conversation("forked", str(child), 0, 100, "codex-rollout")
    assert [(i.kind.value, i.text) for i in conv.items] == [
        ("prompt", "检查“中文”与 emoji 🛠️ 上下文"),
        ("reply", "父会话在分叉点之前的回复。"),
        ("result", "interrupted"),
    ]
    last_seq = conv.latest_seq

    # Subsequent appends to the child extend monotonically without duplicating parent history.
    with child.open("a") as f:
        f.write(_user("子分支继续提问") + _reply("子分支独立回答"))
    polled = reader.poll({"forked": str(child)})["forked"]
    assert [(i.kind.value, i.text) for i in polled] == [
        ("prompt", "子分支继续提问"),
        ("reply", "子分支独立回答"),
    ]
    assert polled[0].seq > last_seq
    full = reader.conversation("forked", str(child), 0, 100, "codex-rollout")
    assert [i.text for i in full.items] == [
        "检查“中文”与 emoji 🛠️ 上下文",
        "父会话在分叉点之前的回复。",
        "interrupted",
        "子分支继续提问",
        "子分支独立回答",
    ]


def test_partial_first_line_waits_for_session_meta_before_locking_offset(tmp_path: Path) -> None:
    home, d1, d2 = _make_home(tmp_path)
    parent = d1 / f"rollout-2026-12-19T17-06-23-{ROOT_ID}.jsonl"
    prefix_text = _meta(ROOT_ID) + _user("parent prompt") + _reply("parent reply")
    parent.write_text(prefix_text)
    end_offset = len(prefix_text.encode("utf-8"))

    child = d2 / f"rollout-2026-12-21T11-51-04-{LEAF_ID}.jsonl"
    meta_line = _meta(LEAF_ID, base=(ROOT_ID, end_offset))
    child.write_text(meta_line[:40])  # incomplete first line (no LF yet)

    reader = Transcripts()
    assert reader.conversation("forked", str(child), 0, 50, "codex-rollout").items == []

    child.write_text(meta_line + _user("child follow-up"))
    items = reader.conversation("forked", str(child), 0, 50, "codex-rollout").items
    assert [i.text for i in items] == ["parent prompt", "parent reply", "child follow-up"]


def test_chained_fork_of_fork_reads_each_ancestor_prefix_in_order(tmp_path: Path) -> None:
    home, d1, d2 = _make_home(tmp_path)
    root = d1 / f"rollout-2026-12-19T01-00-00-{ROOT_ID}.jsonl"
    root_prefix = _meta(ROOT_ID) + _user("R1") + _reply("R1-ans")
    root_end = len(root_prefix.encode("utf-8"))
    root.write_text(root_prefix + _user("R2-after-fork"))

    mid = d1 / f"rollout-2026-12-19T02-00-00-{MID_ID}.jsonl"
    mid_prefix = _meta(MID_ID, base=(ROOT_ID, root_end)) + _user("M1") + _reply("M1-ans")
    mid_end = len(mid_prefix.encode("utf-8"))
    mid.write_text(mid_prefix + _user("M2-after-second-fork"))

    leaf = d2 / f"rollout-2026-12-21T03-00-00-{LEAF_ID}.jsonl"
    leaf.write_text(_meta(LEAF_ID, base=(MID_ID, mid_end)) + _user("L1"))
    _index_threads(home, [(ROOT_ID, str(root)), (MID_ID, str(mid)), (LEAF_ID, str(leaf))])

    reader = Transcripts()
    items = reader.conversation("leaf", str(leaf), 0, 50, "codex-rollout").items
    assert [i.text for i in items] == ["R1", "R1-ans", "M1", "M1-ans", "L1"]


def test_large_parent_tail_window_and_inline_images_across_parent_and_child(tmp_path: Path) -> None:
    home, d1, d2 = _make_home(tmp_path)
    parent = d1 / f"rollout-2026-12-19T17-06-23-{ROOT_ID}.jsonl"
    early = _meta(ROOT_ID) + _user("very early") + '"' + "x" * (TAILS[0] + 1024) + '"\n'
    tail_rows = _image_prompt(PNG + b"parent") + _reply("recent") * FIRST_ITEMS
    parent_prefix = early + tail_rows
    end_offset = len(parent_prefix.encode("utf-8"))
    parent.write_text(parent_prefix + _user("after fork"))

    child = d2 / f"rollout-2026-12-21T11-51-04-{LEAF_ID}.jsonl"
    child.write_text(_meta(LEAF_ID, base=(ROOT_ID, end_offset)) + _image_prompt(PNG + b"child"))
    _index_threads(home, [(ROOT_ID, str(parent)), (LEAF_ID, str(child))])

    reader = Transcripts()
    conv = reader.conversation("forked", str(child), 0, 200, "codex-rollout")
    # Tail starts past the 4MB padding, capturing parent's image + FIRST_ITEMS replies + child's image.
    assert len(conv.items) == FIRST_ITEMS + 2
    parent_img = conv.items[0]
    child_img = conv.items[-1]
    p_ref = parent_img.media[0].inline_id
    c_ref = child_img.media[0].inline_id
    assert p_ref and c_ref and p_ref != c_ref
    assert base64.b64decode(reader.inline(str(child), parent_img.seq, 0, "codex-rollout", p_ref)) == PNG + b"parent"
    assert base64.b64decode(reader.inline(str(child), child_img.seq, 0, "codex-rollout", c_ref)) == PNG + b"child"
    # Bare ordinal is refused once total virtual size exceeds TAILS[0].
    with pytest.raises(NotFound):
        reader.inline(str(child), parent_img.seq, 0, "codex-rollout")

    # Window reads from the very start of the virtual stream (seq=2 is "very early", right after session_meta).
    win = reader.window("forked", str(child), 2, 5, "codex-rollout")
    assert win.items[0].text == "very early"

    # Replacing the parent file invalidates the parent inline image reference.
    parent.write_text(early + _image_prompt(PNG + b"tampered") + _reply("recent") * FIRST_ITEMS)
    with pytest.raises(NotFound):
        reader.inline(str(child), parent_img.seq, 0, "codex-rollout", p_ref)


def test_bare_ordinal_inline_shows_and_search_index_follow_paginated_prefix(tmp_path: Path) -> None:
    home, d1, d2 = _make_home(tmp_path)
    parent = d1 / f"rollout-2026-12-19T17-06-23-{ROOT_ID}.jsonl"
    shown_file = "/srv/proj/chart.png"
    parent_prefix = _meta(ROOT_ID) + _image_prompt(PNG + b"small") + _reply(f"See ![chart]({shown_file}) for details.")
    end_offset = len(parent_prefix.encode("utf-8"))
    parent.write_text(parent_prefix)

    child = d2 / f"rollout-2026-12-21T11-51-04-{LEAF_ID}.jsonl"
    child.write_text(_meta(LEAF_ID, base=(ROOT_ID, end_offset)) + _user("child question"))
    _index_threads(home, [(ROOT_ID, str(parent)), (LEAF_ID, str(child))])

    reader = Transcripts()
    conv = reader.conversation("forked", str(child), 0, 50, "codex-rollout")
    img_item = conv.items[0]
    assert base64.b64decode(reader.inline(str(child), img_item.seq, 0, "codex-rollout")) == PNG + b"small"
    assert reader.shows(str(child), shown_file, "codex-rollout") is True

    # WholeFiles search indexer includes parent prefix messages alongside child messages.
    idx = SearchIndex(tmp_path / "search.db")
    whole = WholeFiles(idx)
    target = Target(key=str(child), session="forked", path=str(child), transcript_format="codex-rollout")
    added, _ = whole.read(target, None, "stamp-1", child.stat().st_size)
    assert added >= 2
    assert any("chart.png" in hit.snippet for hit in idx.search("chart.png", limit=10))
    assert any(hit.session == "forked" and hit.seq == 5 for hit in idx.search("child question", limit=10))


def test_paginated_fork_guards_cycles_missing_parent_symlinks_truncation_and_helpers(tmp_path: Path) -> None:
    home, d1, d2 = _make_home(tmp_path)

    # 1. Missing parent degrades cleanly to reading the child alone.
    orphan = d2 / f"rollout-2026-12-21T01-00-00-{LEAF_ID}.jsonl"
    orphan.write_text(_meta(LEAF_ID, base=(ROOT_ID, 500)) + _user("orphan child"))
    assert [i.text for i in Transcripts().conversation("o", str(orphan), 0, 20, "codex-rollout").items] == [
        "orphan child"
    ]

    # 2. Cycle (A -> B -> A) terminates without looping.
    a = d1 / f"rollout-2026-12-19T01-00-00-{ROOT_ID}.jsonl"
    b = d1 / f"rollout-2026-12-19T02-00-00-{MID_ID}.jsonl"
    a.write_text(_meta(ROOT_ID, base=(MID_ID, 200)) + _user("from A"))
    b.write_text(_meta(MID_ID, base=(ROOT_ID, 200)) + _user("from B"))
    _index_threads(home, [(ROOT_ID, str(a)), (MID_ID, str(b))])
    texts = [i.text for i in Transcripts().conversation("cyc", str(b), 0, 20, "codex-rollout").items]
    assert "from B" in texts

    # 3. Path traversal / symlinked parent in state_5.sqlite is refused.
    secret = tmp_path / "outside.jsonl"
    secret.write_text(_meta(ROOT_ID) + _user("SECRET OUTSIDE"))
    a.unlink()
    link = d1 / f"rollout-2026-12-19T01-00-00-{ROOT_ID}.jsonl"
    link.symlink_to(secret)
    _index_threads(home, [(ROOT_ID, str(secret)), (LEAF_ID, str(orphan))])
    assert [i.text for i in Transcripts().conversation("sec", str(orphan), 0, 20, "codex-rollout").items] == [
        "orphan child"
    ]
    link.unlink()

    # 4. Truncated parent (< end_byte_offset, cut mid-line) drops incomplete fragment cleanly.
    trunc = d1 / f"rollout-2026-12-19T01-00-00-{ROOT_ID}.jsonl"
    trunc.write_text(_meta(ROOT_ID) + _user("intact line") + '{"type":"event_msg","payload":{"truncated":')
    _index_threads(home, [(ROOT_ID, str(trunc)), (LEAF_ID, str(orphan))])
    orphan.write_text(_meta(LEAF_ID, base=(ROOT_ID, 999_999)) + _user("still valid"))
    assert [i.text for i in Transcripts().conversation("tr", str(orphan), 0, 20, "codex-rollout").items] == [
        "intact line",
        "still valid",
    ]

    # 5. Attached helper rollout with history_base stays hidden and rejects inline images.
    helper = d2 / f"rollout-2026-12-21T02-00-00-{SIDE_ID}.jsonl"
    helper.write_text(
        _meta(
            SIDE_ID,
            base=(ROOT_ID, len((_meta(ROOT_ID) + _user("intact line")).encode())),
            thread_source="tui_side_chat",
        )
        + _image_prompt(PNG)
    )
    reader = Transcripts()
    assert reader.conversation("h", str(helper), 0, 20, "codex-rollout").items == []
    assert reader.window("h", str(helper), 1, 20, "codex-rollout").items == []
    with pytest.raises(NotFound):
        reader.inline(str(helper), 2, 0, "codex-rollout")


def test_reading_earlier_crosses_into_the_parent_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Scrolling up a fork reads on past what its follower's tail holds, into what it was forked from."""
    home, d1, d2 = _make_home(tmp_path)
    parent = d1 / f"rollout-2026-12-19T17-06-23-{ROOT_ID}.jsonl"
    prefix = _meta(ROOT_ID) + "".join(_user(f"parent {n} " + "x" * 200) for n in range(100))
    parent.write_text(prefix + _user("after the fork point"))
    child = d2 / f"rollout-2026-12-21T11-51-04-{LEAF_ID}.jsonl"
    child.write_text(
        _meta(LEAF_ID, base=(ROOT_ID, len(prefix.encode())))
        + "".join(_user(f"child {n} " + "y" * 200) for n in range(100))
    )
    _index_threads(home, [(ROOT_ID, str(parent)), (LEAF_ID, str(child))])
    monkeypatch.setattr("muxtower.sessions.transcripts.TAILS", (10_000,))
    monkeypatch.setattr("muxtower.sessions.transcripts.FIRST_ITEMS", 5)
    reader = Transcripts()
    latest = reader.conversation("forked", str(child), 0, 200, "codex-rollout")
    items = list(latest.items)
    assert len(items) < 100
    while (page := reader.earlier("forked", str(child), items[0].seq, 30, "codex-rollout")).items:
        assert page.numbering == latest.numbering and page.items[-1].seq < items[0].seq
        items = page.items + items
    said = [i.text.split(" x")[0].split(" y")[0] for i in items]
    assert said == [f"parent {n}" for n in range(100)] + [f"child {n}" for n in range(100)]
