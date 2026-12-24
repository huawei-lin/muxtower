"""A switched session's ended segments: history, read once however often the conversation is asked for."""

import json
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from muxtower.sessions import stitched
from muxtower.sessions.segments import SessionSegment
from muxtower.sessions.transcripts import Transcripts


def said(text: str) -> str:
    message = {"role": "user", "content": [{"type": "text", "text": text}]}
    return json.dumps({"type": "user", "message": message}) + "\n"


def segment(index: int, path: Path, end_seq: int | None) -> SessionSegment:
    return SessionSegment(
        session_id="s", segment_index=index, runtime="claude", runtime_label="Claude Code", agent_id=None,
        transcript_path=str(path), transcript_key="claude-jsonl", launch_args=None, account=None,
        start_seq=0, end_seq=end_seq, switched_at=datetime(2026, 1, 5, tzinfo=UTC),
    )  # fmt: skip


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The transcripts read through from their start, in order."""
    seen: list[str] = []
    real = stitched._iter_lines

    def counted(kind, path):  # type: ignore[no-untyped-def]
        seen.append(path)
        return real(kind, path)

    monkeypatch.setattr(stitched, "_iter_lines", counted)
    return seen


def texts(segments: list[SessionSegment], transcripts: Transcripts) -> list[str | None]:
    read = stitched.stitched_conversation("s", segments, after=0, limit=200, transcripts=transcripts)
    return [i.text for i in read.items if i.kind == "prompt"]


def test_an_ended_segment_is_read_once_until_its_file_changes(tmp_path: Path, reads: list[str]) -> None:
    ended, live = tmp_path / "ended.jsonl", tmp_path / "live.jsonl"
    ended.write_text(said("before the switch"))
    live.write_text(said("after it"))
    segments, transcripts = [segment(0, ended, 100 * 16), segment(1, live, None)], Transcripts()

    assert texts(segments, transcripts) == ["before the switch", "after it"]
    with live.open("a") as f:
        f.write(said("and more"))
    assert texts(segments, transcripts) == ["before the switch", "after it", "and more"]
    assert reads == [str(ended)]

    with ended.open("a") as f:
        f.write(said("written late"))
    assert texts(segments, transcripts)[:2] == ["before the switch", "written late"]
    assert reads == [str(ended), str(ended)]


def test_readers_at_once_read_an_ended_segment_once(tmp_path: Path, reads: list[str]) -> None:
    """Several devices reconnecting ask together: each parsing a long history for itself left the view blank."""
    ended = tmp_path / "ended.jsonl"
    ended.write_text("".join(said(f"message {n}") for n in range(20_000)))
    segments = [segment(0, ended, 30_000 * 16), segment(1, tmp_path / "live.jsonl", None)]
    got: list[int] = []
    readers = [threading.Thread(target=lambda: got.append(len(texts(segments, Transcripts())))) for _ in range(4)]
    for reader in readers:
        reader.start()
    for reader in readers:
        reader.join()
    assert got == [199] * 4 and reads == [str(ended)]
