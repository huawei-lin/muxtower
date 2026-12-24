import asyncio
import dataclasses
import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.infra.bus import EventBus
from muxtower.sessions.claude_processes import ClaudeProcesses
from muxtower.sessions.transcripts import FIRST_ITEMS, TAILS, ClaudeTranscript, Transcripts
from tests import screens
from tests.fakes import FakeTmux
from tests.test_linking import FakeProcesses


def line(kind: str, text: str, **extra: Any) -> str:
    content = [{"type": "text", "text": text}]
    return json.dumps({"type": kind, "message": {"role": kind, "content": content}, **extra}) + "\n"


def test_reads_the_conversation_and_follows_what_is_appended(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    path.write_text(
        line("user", "fix the build")
        + json.dumps({"type": "queue-operation"}) + "\n"
        + line("assistant", "sub-agent chatter", isSidechain=True)
        + line("user", "<injected>", isMeta=True)
        + line("assistant", "## Fixed\\n\\nAll green.")
    )  # fmt: skip
    transcripts = Transcripts()
    conversation = transcripts.conversation("s1", str(path), 0, 100, "claude-jsonl")
    assert [(i.kind, i.text) for i in conversation.items] == [
        ("prompt", "fix the build"),
        ("reply", "## Fixed\\n\\nAll green."),
    ]

    assert transcripts.poll({"s1": str(path)}) == {}
    with path.open("a") as f:
        f.write(line("user", "now deploy"))
        f.write(line("assistant", "Deployed")[:20])  # half a line: wait for the rest
    (items,) = transcripts.poll({"s1": str(path)}).values()
    assert [i.text for i in items] == ["now deploy"]
    with path.open("a") as f:
        f.write(line("assistant", "Deployed")[20:])
    assert [i.text for i in transcripts.poll({"s1": str(path)})["s1"]] == ["Deployed"]
    assert transcripts.poll({}) == {}  # gone: no longer followed


def test_a_large_transcript_is_read_from_its_end_far_enough_back(tmp_path: Path) -> None:
    path = tmp_path / "big.jsonl"
    with path.open("w") as f:
        f.write(line("user", "the first prompt"))
        f.write(line("assistant", "y" * (TAILS[0] + 1000)))  # one huge event: the first tail is not enough
        f.write(line("assistant", "the latest"))
    items = Transcripts().conversation("s1", str(path), 0, 400, "claude-jsonl").items
    assert [i.text for i in items][0] == "the first prompt" and items[-1].text == "the latest"


def test_a_pane_finds_its_transcript_through_the_process_file(tmp_path: Path) -> None:
    me = os.getpid()
    (tmp_path / "sessions").mkdir()
    (tmp_path / "sessions" / f"{me}.json").write_text(json.dumps({"cwd": "/srv/my.app", "sessionId": "abc"}))
    processes = ClaudeProcesses(tmp_path)
    assert processes.transcript(me) is None  # no file yet
    folder = tmp_path / "projects" / "-srv-my-app"
    folder.mkdir(parents=True)
    (folder / "abc.jsonl").write_text("")
    assert processes.transcript(me) == str(folder / "abc.jsonl")


def test_a_full_screen_session_offers_its_transcript(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                     tmux: FakeTmux, tmp_path: Path) -> None:  # fmt: skip
    path = tmp_path / "t.jsonl"
    path.write_text(line("user", "hello") + line("assistant", "hi there"))
    pane = tmux.add_pane("default", "work", "claude")
    pane.info = dataclasses.replace(pane.info, pid=4242, alternate=True)
    pane.screen = screens.IDLE
    app.state.monitor.processes = FakeProcesses({}, {4242: str(path)})
    app.state.monitor.tick()
    (session,) = client.get("/v1/sessions", headers=auth).json()
    assert session["alt_screen"] is True and session["capabilities"]["conversation"] is True
    assert session["terminal_attached"] is False
    pane.info = dataclasses.replace(pane.info, attached=True)
    app.state.monitor.tick()
    assert client.get("/v1/sessions", headers=auth).json()[0]["terminal_attached"] is True
    conversation = client.get(f"/v1/sessions/{session['id']}/conversation", headers=auth).json()
    assert [i["text"] for i in conversation["items"]] == ["hello", "hi there"]


def test_the_transcript_its_hooks_name_wins_when_written_to_last(app: FastAPI, client: TestClient,
                                                                  auth: dict[str, str], tmux: FakeTmux,
                                                                  tmp_path: Path) -> None:  # fmt: skip
    """The process file can be left naming a transcript Claude Code no longer writes to."""
    import dataclasses

    left, now = tmp_path / "left.jsonl", tmp_path / "now.jsonl"
    left.write_text(line("user", "old") + line("assistant", "stuck here"))
    now.write_text(line("user", "old") + line("assistant", "and on"))
    os.utime(left, (1_000, 1_000))
    pane = tmux.add_pane("default", "work", "claude")
    pane.info = dataclasses.replace(pane.info, pid=4242, alternate=True)
    pane.screen = screens.IDLE
    app.state.monitor.processes = FakeProcesses({}, {4242: str(left)})
    app.state.monitor.tick()
    (session,) = client.get("/v1/sessions", headers=auth).json()
    app.state.sessions.live_of(session["id"]).hook_transcript = str(now)  # as a hook said
    app.state.monitor.tick()
    items = client.get(f"/v1/sessions/{session['id']}/conversation", headers=auth).json()["items"]
    assert items[-1]["text"] == "and on"
    os.utime(now, (1_000, 1_000))  # and when the process file names one written to since, that one
    os.utime(left, None)
    app.state.monitor.tick()
    items = client.get(f"/v1/sessions/{session['id']}/conversation", headers=auth).json()["items"]
    assert items[-1]["text"] == "stuck here"


def test_a_transcript_that_says_it_went_on_elsewhere_is_followed_there(tmp_path: Path) -> None:
    """Claude Code moved the conversation (a job, another folder) and left the process file behind."""
    from muxtower.sessions.claude_processes import continued

    first, job, now = (
        "376afc00-a76b-462b-a5b3-41179efb8e49",
        "9df33ad1-0b2b-4dcf-9825-dbda6e3183af",
        "93a0d3fc-1e27-4466-a8d8-96a0fce56a08",
    )
    (tmp_path / "-Users-me-Documents").mkdir()
    (tmp_path / "-Users-me-Documents-quant").mkdir()

    def went_on(to: str) -> str:
        return json.dumps({"type": "continued-in", "continuedInSessionId": to, "sessionId": "x"}) + "\n"

    (tmp_path / "-Users-me-Documents" / f"{first}.jsonl").write_text(line("user", "hi") + went_on(job))
    (tmp_path / "-Users-me-Documents" / f"{job}.jsonl").write_text(line("user", "on") + went_on(now))
    (tmp_path / "-Users-me-Documents-quant" / f"{now}.jsonl").write_text(line("user", "here now"))
    assert continued(tmp_path / "-Users-me-Documents" / f"{first}.jsonl", tmp_path).endswith(f"-quant/{now}.jsonl")
    plain = tmp_path / "-Users-me-Documents" / "plain.jsonl"
    plain.write_text(line("user", "nothing moved"))
    assert continued(plain, tmp_path) == str(plain)


def test_an_unreadable_transcript_is_told_of_once_an_hour_not_each_read(tmp_path: Path, caplog: Any) -> None:
    from muxtower.sessions import transcripts as module

    path = tmp_path / "gone.jsonl"
    followed = module._Followed(str(path), "claude-jsonl")
    reader = Transcripts.__new__(Transcripts)
    for _ in range(5):
        assert reader._read(followed) == []
    assert sum("cannot read transcript" in r.message for r in caplog.records) == 1
    followed.warned -= module.WARN_EVERY  # an hour on
    reader._read(followed)
    assert sum("cannot read transcript" in r.message for r in caplog.records) == 2


def test_a_message_taken_in_mid_turn_and_pasted_text_read_as_typed(tmp_path: Path) -> None:
    """Typed while Claude Code works, a message it takes in with a tool's result is recorded only as a
    `queued_command` attachment; pasted text comes wrapped in `<pasted_content>` tags. Both read as typed."""
    queued = {
        "type": "attachment",
        "uuid": "q1",
        "timestamp": "2026-11-10T09:00:05Z",
        "attachment": {
            "type": "queued_command",
            "prompt": [{"type": "text", "text": "also check the docs"}],
            "commandMode": "prompt",
            "origin": {"kind": "human"},
        },
    }
    notice = {**queued, "attachment": {**queued["attachment"], "prompt": "<task-notification>done</task-notification>"}}
    other = {"type": "attachment", "attachment": {"type": "hook_success", "content": "ok"}}
    path = tmp_path / "s.jsonl"
    path.write_text(
        line("user", 'Before\n\n<pasted_content id="ab12">\nline one\n\nline two\n</pasted_content id="ab12">')
        + json.dumps({"type": "queue-operation", "operation": "enqueue", "content": "also check the docs"}) + "\n"
        + line("assistant", "Working on it")
        + json.dumps(queued) + "\n"
        + json.dumps(notice) + "\n"
        + json.dumps(other) + "\n"
        + line("assistant", "Docs checked too")
    )  # fmt: skip
    items = Transcripts().conversation("s1", str(path), 0, 100, "claude-jsonl").items
    assert [(i.kind, i.text) for i in items] == [
        ("prompt", "Before\n\nline one\n\nline two"),
        ("reply", "Working on it"),
        ("prompt", "also check the docs"),
        ("reply", "Docs checked too"),
    ]


def test_a_compaction_and_a_clear_show_as_typed_and_ask_for_no_reply(tmp_path: Path) -> None:
    """Claude Code's own commands in its transcript, shaped as it writes them: the command as typed, its output, and
    for a compaction its boundary and summary; then /clear moves the conversation to a new transcript, followed
    there."""
    command = "<command-name>/{0}</command-name>\n<command-message>{0}</command-message>\n<command-args></command-args>"
    caveat = "<local-command-caveat>Caveat: the messages below were generated by the user while running local commands."
    old = tmp_path / "old.jsonl"
    old.write_text(
        line("user", "Plan the launch") + line("assistant", "Here is the plan.")
        + json.dumps({"type": "system", "subtype": "compact_boundary", "compactMetadata": {"trigger": "manual"}}) + "\n"
        + line("user", "This session is being continued from a previous conversation…", isCompactSummary=True)
        + line("user", caveat, isMeta=True)
        + line("user", command.format("compact"))
        + line("user", "<local-command-stdout>Compacted</local-command-stdout>")
    )  # fmt: skip
    transcripts = Transcripts()
    shown = transcripts.conversation("s1", str(old), 0, 100, "claude-jsonl")
    assert [i.text for i in shown.items] == ["Plan the launch", "Here is the plan.", "/compact"]
    builder = transcripts._followed["s1"].builder
    assert isinstance(builder, ClaudeTranscript) and builder._local == {shown.items[-1].seq}

    new = tmp_path / "new.jsonl"  # /clear: a new conversation, in a new transcript, its output a system event
    stdout = {"type": "system", "subtype": "local_command", "content": "<local-command-stdout></local-command-stdout>"}
    new.write_text(
        line("user", caveat, isMeta=True)
        + line("user", command.format("clear"))
        + json.dumps({**stdout, "level": "info", "commandRun": {"command": "clear", "args": ""}}) + "\n"
    )  # fmt: skip
    (items,) = transcripts.poll({"s1": str(new)}).values()
    assert [i.text for i in items] == ["/clear"] and items[0].seq < shown.latest_seq  # the app reads it again
    after = transcripts.conversation("s1", str(new), 0, 100, "claude-jsonl")
    assert [i.text for i in after.items] == ["/clear"] and after.latest_seq < shown.latest_seq
    assert (shown.thread, after.thread) == ("old", "new")  # another conversation: the app shows it in place of all
    builder = transcripts._followed["s1"].builder
    assert isinstance(builder, ClaudeTranscript) and builder._local == {items[0].seq}
    with new.open("a") as f:
        f.write(line("user", "What does this screenshot show?"))
    assert [i.text for i in transcripts.poll({"s1": str(new)})["s1"]] == ["What does this screenshot show?"]
    assert builder._local == {items[0].seq}  # a real message asks for a reply


def test_a_burst_of_items_in_one_poll_is_passed_on_whole(tmp_path: Path) -> None:
    """Only the first read of a transcript the session moved to is cut to its latest (its earlier part is read when
    the app reads the conversation again); what is appended to one followed is never cut."""
    path = tmp_path / "s.jsonl"
    path.write_text(line("user", "go"))
    transcripts = Transcripts()
    transcripts.conversation("s1", str(path), 0, 100, "claude-jsonl")
    with path.open("a") as f:
        f.write("".join(line("assistant", f"step {n}") for n in range(FIRST_ITEMS + 50)))
    assert len(transcripts.poll({"s1": str(path)})["s1"]) == FIRST_ITEMS + 50
    moved = tmp_path / "moved.jsonl"
    moved.write_text("".join(line("assistant", f"step {n}") for n in range(FIRST_ITEMS + 50)))
    assert len(transcripts.poll({"s1": str(moved)})["s1"]) == FIRST_ITEMS


def test_what_the_tail_does_not_reach_is_read_a_page_at_a_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Scrolling up reads on to the conversation's first message, numbered as the latest are."""
    monkeypatch.setattr("muxtower.sessions.transcripts.TAILS", (20_000,))
    monkeypatch.setattr("muxtower.sessions.transcripts.FIRST_ITEMS", 5)
    path = tmp_path / "s.jsonl"
    said = [f"message {n} " + "x" * 200 for n in range(600)]  # more than a read holds, and than the items kept
    path.write_text("".join(line("user" if n % 2 == 0 else "assistant", text) for n, text in enumerate(said)))
    transcripts = Transcripts()
    latest = transcripts.conversation("s1", str(path), 0, 200, "claude-jsonl")
    assert 0 < len(latest.items) < 200 and latest.items[0].seq > 16  # read from its end
    items = list(latest.items)
    while (page := transcripts.earlier("s1", str(path), items[0].seq, 50, "claude-jsonl")).items:
        assert len(page.items) <= 50 and page.items[-1].seq < items[0].seq
        assert page.numbering == latest.numbering and page.thread == latest.thread
        items = page.items + items
    assert [i.text for i in items] == said
    assert len({i.seq for i in items}) == len(items) and items[0].seq == 16  # line 1


def test_the_route_reads_what_is_before(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    path = tmp_path / "t.jsonl"
    path.write_text(line("user", "one") + line("assistant", "two") + line("user", "three"))
    pane = tmux.add_pane("default", "work", "claude")
    pane.info = dataclasses.replace(pane.info, pid=4242, alternate=True)
    pane.screen = screens.IDLE
    app.state.monitor.processes = FakeProcesses({}, {4242: str(path)})
    app.state.monitor.tick()
    (session,) = client.get("/v1/sessions", headers=auth).json()
    url = f"/v1/sessions/{session['id']}/conversation"
    latest = client.get(url, headers=auth, params={"limit": 1}).json()["items"]
    assert [i["text"] for i in latest] == ["three"]
    before = client.get(url, headers=auth, params={"limit": 200, "before": latest[0]["seq"]}).json()["items"]
    assert [i["text"] for i in before] == ["one", "two"]
    assert client.get(url, headers=auth, params={"before": before[0]["seq"]}).json()["items"] == []
    assert client.get(url, params={"before": 100}).status_code == 401


def texts(items: list[Any]) -> list[str]:
    return [i.text for i in items]


def append(path: Path, *lines: str) -> None:
    with path.open("a") as f:
        f.write("".join(lines))


@pytest.mark.parametrize("read", ["latest", "newer", "earlier"])
def test_a_read_by_someone_else_takes_nothing_from_the_stream(tmp_path: Path, read: str) -> None:
    """Another device, a push, a teammate: each reads through the follower the stream is told from."""
    path = tmp_path / "s.jsonl"
    path.write_text(line("user", "go"))
    transcripts = Transcripts()
    [first] = transcripts.conversation("s1", str(path), 0, 100, "claude-jsonl").items
    append(path, line("assistant", "done"))
    if read == "earlier":
        transcripts.earlier("s1", str(path), first.seq + 1, 100, "claude-jsonl")
    else:
        transcripts.conversation("s1", str(path), 0 if read == "latest" else first.seq, 1, "claude-jsonl")
    append(path, line("assistant", "and more"))
    transcripts.conversation("s1", str(path), 0, 100, "claude-jsonl")
    assert texts(transcripts.poll({"s1": str(path)})["s1"]) == ["done", "and more"]
    assert transcripts.poll({"s1": str(path)}) == {}  # told once


def test_a_tool_result_read_by_someone_else_still_reaches_the_stream(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "make"}}
    result = {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}
    path.write_text(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [call]}}) + "\n")
    transcripts = Transcripts()
    [before] = transcripts.conversation("s1", str(path), 0, 100, "claude-jsonl").items
    append(path, json.dumps({"type": "user", "message": {"role": "user", "content": [result]}}) + "\n")
    [after] = transcripts.conversation("s1", str(path), 0, 100, "claude-jsonl").items
    assert after.seq == before.seq and after.status != before.status  # changed in place: nothing newer to notice
    assert [i.status for i in transcripts.poll({"s1": str(path)})["s1"]] == [after.status]


def test_what_a_first_read_missed_is_told_however_it_is_read_next(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    path.touch()
    transcripts = Transcripts()
    assert transcripts.conversation("s1", str(path), 0, 100, "claude-jsonl").items == []
    append(path, line("user", "go"))
    transcripts.conversation("s1", str(path), 0, 100, "claude-jsonl")
    assert texts(transcripts.poll({"s1": str(path)})["s1"]) == ["go"]


def test_a_new_conversation_read_by_someone_else_first_is_still_told(tmp_path: Path) -> None:
    old, new = tmp_path / "old.jsonl", tmp_path / "new.jsonl"
    old.write_text(line("user", "go"))
    new.write_text(line("user", "again"))
    transcripts = Transcripts()
    transcripts.conversation("s1", str(old), 0, 100, "claude-jsonl")
    transcripts.conversation("s1", str(new), 0, 100, "claude-jsonl")  # /clear, seen by a request before the poll
    assert texts(transcripts.poll({"s1": str(new)})["s1"]) == ["again"]


def test_the_loop_tells_what_is_appended_within_a_second(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    path.write_text(line("user", "go"))
    transcripts = Transcripts()
    asked: list[float] = []

    def paths() -> dict[str, str]:
        asked.append(0)
        return {"s1": str(path)}

    async def run() -> None:
        bus = EventBus()
        heard: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("conversation:s1", heard)
        task = asyncio.create_task(transcripts.run_loop(bus, paths))
        try:
            await asyncio.sleep(0.7)
            assert not asked  # nothing followed: nothing to look up
            transcripts.conversation("s1", str(path), 0, 100, "claude-jsonl")
            await asyncio.sleep(0.6)
            append(path, line("assistant", "done"))
            _, news = await asyncio.wait_for(heard.get(), 0.8)
            assert texts(news.items) == ["done"]
            assert len(asked) == 1  # listing the sessions costs more than a look at their files
        finally:
            task.cancel()

    asyncio.run(run())


def test_a_session_read_after_the_loop_asked_for_paths_is_not_dropped(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    path.write_text(line("user", "go"))
    transcripts = Transcripts()
    transcripts.conversation("s1", str(path), 0, 100, "claude-jsonl")
    assert transcripts.poll({}, {}) == {}  # not among those the paths were asked for: left alone
    append(path, line("assistant", "done"))
    assert texts(transcripts.poll({"s1": str(path)})["s1"]) == ["done"]


def _said(fmt: str, n: int) -> str:
    """One reply of `fmt`'s transcript."""
    text = f"r{n} " + "x" * 900
    at = "2026-01-05T12:00:00Z"
    if fmt == "claude-jsonl":
        message = {"role": "assistant", "id": f"m{n}", "content": [{"type": "text", "text": text}]}
        return json.dumps({"type": "assistant", "uuid": f"u{n}", "timestamp": at, "message": message}) + "\n"
    if fmt == "codex-rollout":
        payload = {"type": "agent_message", "message": text}
        return json.dumps({"type": "event_msg", "timestamp": at, "payload": payload}) + "\n"
    row = {"type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE", "created_at": at, "content": text}
    return json.dumps(row) + "\n"


@pytest.mark.parametrize("fmt", ["claude-jsonl", "codex-rollout", "agy-jsonl"])
def test_an_item_keeps_its_number_however_much_of_the_file_was_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fmt: str
) -> None:
    """A page keeps the numbers it was given. A restarted daemon that reads a grown file from its end must
    not give lower ones: the page then never sees anything as newer than what it has."""
    monkeypatch.setattr("muxtower.sessions.transcripts.TAILS", (20_000,))
    monkeypatch.setattr("muxtower.sessions.transcripts.FIRST_ITEMS", 5)
    monkeypatch.setenv("HOME", str(tmp_path))
    cid = "00000000-0000-4000-8000-000000000001"  # where agy keeps a conversation; a name the others take too
    path = tmp_path / ".gemini/antigravity-cli/brain" / cid / ".system_generated/logs/transcript.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("".join(_said(fmt, n) for n in range(5)))
    before = Transcripts()
    before.conversation("s", str(path), 0, 100, fmt)  # read while small: from its start
    with path.open("a") as f:
        f.write("".join(_said(fmt, n) for n in range(5, 60)))
    same = before.conversation("s", str(path), 0, 100, fmt)
    restarted = Transcripts()
    again = restarted.conversation("s", str(path), 0, 100, fmt)

    numbered = {i.text: i.seq for i in same.items}
    assert 0 < len(again.items) < 60  # read from its end
    assert [(i.seq, i.text) for i in again.items] == [(numbered[i.text], i.text) for i in again.items]
    assert again.latest_seq == same.latest_seq and again.numbering == same.numbering
    items = list(again.items)
    while (page := restarted.earlier("s", str(path), items[0].seq, 10, fmt)).items:
        items = page.items + items
    assert [(i.seq, i.text) for i in items] == sorted((seq, text) for text, seq in numbered.items())
