"""Conversation, search and working folder share a single guarded log."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from muxtower.agents.agy import transcript
from muxtower.agents.agy_files import default_home, open_public, public_file
from muxtower.claude_conversation import SLOTS
from muxtower.search.index import SearchIndex, Source
from muxtower.search.indexer import Indexer
from muxtower.sessions.transcript_cwd import TranscriptCwds
from muxtower.sessions.transcripts import Transcripts

CID = "11111111-2222-4333-8444-555555555555"
KEY = "agy-jsonl"


@pytest.fixture
def log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path)
    monkeypatch.setenv("HOME", str(alias))
    path = default_home() / "brain" / CID / ".system_generated/logs/transcript.jsonl"
    path.parent.mkdir(parents=True)
    return path


def line(kind: str, **row: object) -> str:
    return json.dumps(dict(type=kind, **row)) + "\n"


def command(path: str) -> str:
    return line(
        "PLANNER_RESPONSE",
        source="MODEL",
        tool_calls=[
            {"name": "run_command", "args": {"Cwd": json.dumps(path), "CommandLine": '"cd /guess"', "secret": "hidden"}}
        ],
    )


def test_public_search_follows_same_rows_and_seq_after_upgrade(log: Path, tmp_path: Path) -> None:
    log.write_text(
        line("USER_INPUT", source="USER_EXPLICIT", content="<USER_REQUEST>Find launch</USER_REQUEST>hidden")
        + line("USER_INPUT", source="SYSTEM", content="hidden")
        + line("USER_INPUT", content="<USER_REQUEST>hidden")
        + line("PLANNER_RESPONSE", source="OTHER", content="hidden")
        + line("GENERIC", content="hidden")
        + command("/project")
        + line("PLANNER_RESPONSE", thinking="public reasoning", content="Launch ready")
    )
    path = str(log)
    session = SimpleNamespace(id="s", node=None, state="idle", archived_at=None, runtime="example")
    local = SimpleNamespace(
        repo=SimpleNamespace(get=lambda sid: session), transcript_of=lambda sid: path, transcript_key=lambda name: KEY
    )
    directory = SimpleNamespace(recent=lambda tick: [session], local=local)
    indexer = Indexer(SearchIndex(tmp_path / "search.db"), directory, None, lambda: True, budget=1)
    st = log.stat()
    indexer.index.add(Source("file:" + path, "s", st.st_size, 7, f"{st.st_size}:{st.st_mtime_ns}"), [])
    assert sum(indexer.tick() for _ in range(7)) == 2
    assert indexer.read_bytes == st.st_size
    assert indexer.tick() == 0 and indexer.read_bytes == st.st_size
    reader = Transcripts()
    result = reader.conversation("s", path, 0, 10, KEY)
    assert [i.text for i in result.items] == ["Find launch", "cd /guess", "Launch ready"]
    assert result.items[-1].thinking == "public reasoning"
    assert "hidden" not in result.model_dump_json()
    assert indexer.index.search("hidden") == []
    assert indexer.index.search("guess") == []
    hits = indexer.index.search("launch")
    assert sorted(h.seq for h in hits) == [SLOTS, 7 * SLOTS]
    for hit in hits:
        assert reader.window("s", path, hit.seq, 1, KEY).items[0].seq == hit.seq
    with log.open("a") as f:
        f.write(line("PLANNER_RESPONSE", content="Append"))
    assert indexer.tick() == 1
    assert [h.seq for h in indexer.index.search("Append")] == [8 * SLOTS]
    assert reader.poll({"s": path})["s"][0].text == "Append"
    log.rename(log.with_name("transcript_full.jsonl"))
    log.symlink_to(log.with_name("transcript_full.jsonl"))
    assert reader.conversation("s", path, 0, 10, KEY).items == []
    assert reader.window("s", path, SLOTS, 1, KEY).items == []
    assert indexer.tick() == 0 and indexer.index.search("launch") == []


def test_folder_only_from_explicit_complete_commands(log: Path) -> None:
    log.write_text(command("/first") + line("GENERIC", cwd="/hidden") + command("relative") + command("/a/../b"))
    cwds = TranscriptCwds()
    assert cwds.latest(str(log), KEY) == "/first"
    assert cwds.latest(str(log), KEY) == "/first" and cwds.reads == 1
    with log.open("a") as f:
        f.write(command("/second").rstrip())
    assert cwds.latest(str(log), KEY) == "/first"
    with log.open("a") as f:
        f.write("\n")
    assert cwds.latest(str(log), KEY) == "/second"
    log.write_text(command("/third"))
    assert cwds.latest(str(log), KEY) == "/third"
    log.unlink()
    assert cwds.latest(str(log), KEY) is None


def test_private_hint_is_never_opened(log: Path) -> None:
    private = log.with_name("transcript_full.jsonl")
    private.write_text(command("/hidden"))
    assert transcript(CID, str(private.resolve())) == str(log)
    assert not public_file(str(log))
    for key in [KEY, None]:
        assert TranscriptCwds().latest(str(private), key) is None
        assert Transcripts().conversation("s", str(private), 0, 10, key).items == []
    with pytest.raises(OSError):
        open_public(str(private))
    os.link(private, log)
    assert not public_file(str(log))
    with pytest.raises(OSError):
        open_public(str(log))


@pytest.mark.parametrize(
    "part", [".gemini", "antigravity-cli", "brain", CID, ".system_generated", "logs", "transcript.jsonl"]
)
def test_no_symlink_below_home(log: Path, part: str, tmp_path: Path) -> None:
    log.write_text(command("/private"))
    current = next(p for p in (log, *log.parents) if p.name == part)
    moved = tmp_path / "elsewhere"
    current.rename(moved)
    current.symlink_to(moved)
    assert transcript(CID, str(log)) is None
    assert not public_file(str(log))
    with pytest.raises(OSError):
        open_public(str(log))


def test_tool_call_details_cover_agy_1_6_tools(log: Path) -> None:
    log.write_text(
        line(
            "PLANNER_RESPONSE",
            source="MODEL",
            tool_calls=[
                {"name": "search_web", "args": {"query": '"muxtower antigravity"'}},
                {"name": "manage_task", "args": {"Action": '"status"', "TaskId": '"task-42"'}},
                {"name": "invoke_subagent", "args": {"Role": '"Codebase Researcher"'}},
                {"name": "run_workflow", "args": {"Description": '"Fan out module checks"'}},
                {"name": "ask_question", "args": {"questions": [{"question": '"Pick a layout?"'}]}},
                {
                    "name": "update_steps",
                    "args": {
                        "steps": [
                            {"title": '"Audit"', "status": "done"},
                            {"title": '"Deploy cluster"', "status": "in_progress"},
                        ]
                    },
                },
                {"name": "swarm", "args": {"action": '"add"', "name": '"worker-1"'}},
            ],
        )
    )
    items = Transcripts().conversation("s", str(log), 0, 20, KEY).items
    assert [(i.tool_name, i.text) for i in items] == [
        ("search_web", "muxtower antigravity"),
        ("manage_task", "status task-42"),
        ("invoke_subagent", "Codebase Researcher"),
        ("run_workflow", "Fan out module checks"),
        ("ask_question", "Pick a layout?"),
        ("update_steps", "Deploy cluster"),
        ("swarm", "add worker-1"),
    ]


def whole(log: Path) -> Path:
    return log.with_name("transcript_full.jsonl")


def reply(text: str) -> str:
    return line("PLANNER_RESPONSE", source="MODEL", content=text)


def test_clipped_text_is_read_whole(log: Path, tmp_path: Path) -> None:
    # agy clips long fields in the public log and keeps them whole beside it, one row for one row.
    prompt = "<USER_REQUEST>Ask {}</USER_REQUEST>"
    call = {"name": "run_command", "args": {"CommandLine": json.dumps("echo <truncated 3 bytes>")}}
    log.write_text(
        line("USER_INPUT", source="USER_EXPLICIT", content=prompt.format("<truncated 9 bytes>"))
        + line("PLANNER_RESPONSE", source="MODEL", tool_calls=[call])
        + reply("head <truncated 789 bytes> tail")
    )
    call["args"]["CommandLine"] = '"quoted program" --flag'
    whole(log).write_text(
        line("USER_INPUT", source="USER_EXPLICIT", content=prompt.format("everything"))
        + line("PLANNER_RESPONSE", source="MODEL", tool_calls=[call])
        + reply("head middle tail")
    )
    path = str(log)
    said = ["Ask everything", '"quoted program" --flag', "head middle tail"]
    reader = Transcripts()
    assert [i.text for i in reader.conversation("s", path, 0, 10, KEY).items] == said
    assert [i.text for i in reader.window("s", path, SLOTS, 10, KEY).items] == said
    session = SimpleNamespace(id="s", node=None, state="idle", archived_at=None, runtime="example")
    local = SimpleNamespace(
        repo=SimpleNamespace(get=lambda sid: session), transcript_of=lambda sid: path, transcript_key=lambda name: KEY
    )
    directory = SimpleNamespace(recent=lambda tick: [session], local=local)
    indexer = Indexer(SearchIndex(tmp_path / "search.db"), directory, None, lambda: True)
    assert indexer.tick() == 2  # the prompt and the reply
    assert [h.seq for h in indexer.index.search("middle")] == [3 * SLOTS]
    with whole(log).open("a") as f:
        f.write(reply("appended whole"))
    with log.open("a") as f:
        f.write(reply("appended <truncated 5 bytes>"))
    assert [i.text for i in reader.poll({"s": path})["s"]] == ["appended whole"]
    assert indexer.tick() == 1


def test_index_and_follower_start_over_when_the_whole_log_appears(log: Path, tmp_path: Path) -> None:
    log.write_text(reply("head <truncated 789 bytes> tail"))
    path = str(log)
    session = SimpleNamespace(id="s", node=None, state="idle", archived_at=None, runtime="example")
    local = SimpleNamespace(
        repo=SimpleNamespace(get=lambda sid: session), transcript_of=lambda sid: path, transcript_key=lambda name: KEY
    )
    directory = SimpleNamespace(recent=lambda tick: [session], local=local)
    indexer = Indexer(SearchIndex(tmp_path / "search.db"), directory, None, lambda: True)
    reader = Transcripts()
    assert reader.conversation("s", path, 0, 10, KEY).items[0].text == "head <truncated 789 bytes> tail"
    assert indexer.tick() == 1
    whole(log).write_text(reply("head " + "middle " * 40 + "tail") + reply("next"))
    assert [i.text for i in reader.poll({"s": path})["s"]] == ["head " + "middle " * 40 + "tail", "next"]
    assert indexer.tick() == 2
    assert [h.seq for h in indexer.index.search("middle")] == [SLOTS]
    assert indexer.index.search("truncated") == []


@pytest.mark.parametrize("unsafe", ["symlink", "hardlink", "directory"])
def test_unsafe_whole_log_is_not_read(log: Path, tmp_path: Path, unsafe: str) -> None:
    log.write_text(reply("public"))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text(reply("hidden"))
    if unsafe == "symlink":
        whole(log).symlink_to(elsewhere)
    elif unsafe == "hardlink":
        os.link(elsewhere, whole(log))
    else:
        whole(log).mkdir()
    assert [i.text for i in Transcripts().conversation("s", str(log), 0, 10, KEY).items] == ["public"]
