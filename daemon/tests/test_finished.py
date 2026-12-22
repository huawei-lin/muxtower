"""One turn is told once, by both that watch sessions (the concierge, `watch_session`): on evidence of the turn, never
because its reply reads differently, is missing for a while, or comes from another log."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.agent_text import DETAIL_LIMIT, truncate
from muxtower.concierge.service import ConciergeService
from muxtower.concierge.store import FileConciergeStore
from muxtower.errors import Conflict
from muxtower.hooks.events import HookEvent, apply_event
from muxtower.hooks.linked import LinkedEvent, LinkedKind
from muxtower.runtimes.models import AgentState as S
from muxtower.sessions.finished import PAGE, Told, Turns
from muxtower.sessions.live import HookState
from muxtower.sessions.models import Conversation, ConversationItem, CreateSession, PendingAction, TurnError
from muxtower.sessions.models import ConversationItemKind as Kind
from muxtower.sessions.watches import SessionWatches

pytestmark = pytest.mark.usefixtures("signed_in")
LIMIT = "You've hit your limit · resets 3am"
T0 = datetime(2026, 1, 5, 12, tzinfo=UTC)


class World:
    """One session, its logs, and the clock."""

    def __init__(self) -> None:
        self.now = T0
        self.state, self.text, self.attention = S.IDLE, None, False
        self.turn: tuple[str, float] | None = None
        self.logs: dict[str, list[ConversationItem]] = {"t1": []}
        self.log: str | None = "t1"  # the one read; None: it cannot be read
        self.reads = 0
        self.capable = True
        self.pending: PendingAction | None = None
        self.numbering: str | None = None
        self.timed = True  # whether its items say when they were written

    def clock(self) -> datetime:
        return self.now

    def later(self, seconds: float = 60) -> None:
        self.now += timedelta(seconds=seconds)

    def item(self, kind: Kind, text: str = "x", log: str | None = None, at: datetime | None = None) -> None:
        items = self.logs.setdefault(log or self.log or "t1", [])
        items.append(ConversationItem(seq=16 * (len(items) + 1), at=at or self.now, kind=kind, text=text))

    def stop(self, text: str) -> None:
        """Its hook says a turn ended with this reply."""
        self.state, self.text, self.turn = S.IDLE, truncate(text), (truncate(text), self.now.timestamp())

    # the directory both read

    def find(self, _id: str) -> Any:
        return SimpleNamespace(
            id="w", name="worker", state=self.state, last_message=self.text, reply_summary=None, pending=self.pending,
            needs_attention=self.attention, archived_at=None, remote_id="rc", output_at=None, updated_at=self.now,
            capabilities=SimpleNamespace(conversation=self.capable),
        )  # fmt: skip

    get = find

    def replied(self, _id: str) -> tuple[str, float] | None:
        return self.turn

    def conversation(self, _id: str, after: int, limit: int) -> Conversation:
        self.reads += 1
        if self.log is None:
            raise Conflict("not now")
        newer = [i for i in self.logs[self.log] if i.seq > after]
        items = newer[-limit:] if after == 0 else newer[:limit]
        latest = max((i.seq for i in self.logs[self.log]), default=0)
        return Conversation(
            session_id="w", items=items, latest_seq=latest, thread=None if self.log == "rc" else self.log,
            numbering=self.numbering,
        )  # fmt: skip

    def renumber(self, by: int, timed: bool = True) -> None:
        """Its log as it is rebuilt after a restart: the same items, other numbers."""
        self.numbering = f"{self.numbering}+"
        kept = [i for i in self.logs["t1"] if i.kind != Kind.APPROVAL]
        self.logs["t1"] = [
            i.model_copy(update={"seq": n + by, "at": i.at if timed else None}) for n, i in enumerate(kept, 1)
        ]

    def add(self, kind: Kind, text: str, timed: bool = True) -> None:
        """One more item, numbered on from the last."""
        items = self.logs["t1"]
        seq = max((i.seq for i in items), default=0) + 1
        items.append(ConversationItem(seq=seq, at=self.now if timed else None, kind=kind, text=text))


class Caller:
    def __init__(self, world: World, look: Callable[[], list[str]], watch: Callable[[], None]) -> None:
        self.world, self.look, self.watch = world, look, watch


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def concierge(make_app: Callable[..., FastAPI], tmp_path: Path, world: World) -> Callable[[], ConciergeService]:
    app = make_app(**{"concierge.enabled": True, "concierge.cwd": tmp_path / "home"})
    kept = app.state.concierge

    def start() -> ConciergeService:
        """As the daemon starts it: from what is on disk."""
        store = FileConciergeStore(kept.store.path, kept.store.files_dir)
        found = ConciergeService(
            kept.settings, kept.sessions, kept.directory, app.state.tokens, store, kept.events, lambda _: None, "0.0.0"
        )
        found.directory = world  # type: ignore[assignment]
        found.turns = Turns(world, world.clock)  # type: ignore[arg-type]
        return found

    return start


@pytest.fixture(params=["concierge", "watch_session"])
def caller(request: pytest.FixtureRequest, world: World, concierge: Callable[[], ConciergeService]) -> Caller:
    if request.param == "concierge":
        service = concierge()
        return Caller(world, service.updates, lambda: service.watch("w") and None)
    watches = SessionWatches(world)  # type: ignore[arg-type]
    watches.turns = Turns(world, world.clock)  # type: ignore[arg-type]
    told = [0]

    def look() -> list[str]:
        watches.updates()
        lines = [t.line for t in watches.recorded("me", told[0])]
        told[0] += len(lines)
        return lines

    return Caller(world, look, lambda: watches.watch("me", "w") and None)


def says(world: World, text: str, log: str | None = None) -> None:
    """A turn its log alone reports: no hook."""
    world.item(Kind.PROMPT, log=log)
    world.item(Kind.REPLY, text, log=log)
    world.text = text


# --- through both callers ---------------------------------------------------------------------


def test_a_turn_is_told_once_whichever_evidence_comes_first(caller: Caller, world: World) -> None:
    says(world, "one")
    caller.watch()
    assert caller.look() == []
    world.later()
    world.stop("two")  # its log lags
    [line] = caller.look()
    assert "finished a turn" in line and '"two"' in line and "after=32)" in line
    world.later()
    world.item(Kind.PROMPT)
    world.item(Kind.REPLY, "on it", at=world.now - timedelta(seconds=90))
    world.item(Kind.REPLY, "two", at=world.now - timedelta(seconds=61))
    assert caller.look() == [] and caller.look() == []
    world.later()
    world.stop("three")
    [line] = caller.look()
    assert '"three"' in line


def test_a_reply_missing_or_a_state_unknown_for_a_while_is_no_turn(caller: Caller, world: World) -> None:
    says(world, LIMIT)
    caller.watch()
    for state, text in [(S.IDLE, None), (S.UNKNOWN, None), (S.IDLE, LIMIT), (S.UNKNOWN, LIMIT), (S.UNKNOWN, "other"),
                        (S.IDLE, ""), (S.IDLE, LIMIT)]:  # fmt: skip
        world.later()
        world.state, world.text = state, text
        assert caller.look() == []


def test_a_state_unknown_in_between_does_not_ask_the_owner_again(caller: Caller, world: World) -> None:
    caller.watch()
    world.state, world.attention = S.NEEDS_PERMISSION, True
    assert "needs the owner" in caller.look()[0]
    world.state, world.attention = S.UNKNOWN, False
    assert caller.look() == []
    world.state, world.attention = S.NEEDS_PERMISSION, True
    assert caller.look() == []


def test_a_reply_cut_by_its_hook_and_whole_in_the_other_log_is_one_reply(caller: Caller, world: World) -> None:
    long = "word " * DETAIL_LIMIT
    caller.watch()
    world.later()
    world.item(Kind.REPLY, long)
    world.item(Kind.REPLY, long, log="rc", at=world.now + timedelta(milliseconds=300))
    world.stop(long)
    assert len(caller.look()) == 1
    for log, text in [("rc", long), ("t1", truncate(long)), ("rc", truncate(long)), ("t1", long)]:
        world.later()
        world.log, world.text = log, text
        assert caller.look() == []


def test_a_lagging_log_showing_the_reply_before_is_no_turn(caller: Caller, world: World) -> None:
    says(world, "one")
    says(world, "one", log="rc")
    caller.watch()
    world.later()
    world.stop("two")
    assert len(caller.look()) == 1
    hook, world.turn = world.turn, None
    for log in ("t1", "rc"):  # the pane's own text gone, the log behind; then it catches up
        world.log, world.text = log, "one"
        assert caller.look() == [] and caller.look() == []
        world.item(Kind.REPLY, "two", at=world.now + timedelta(seconds=-1))
        world.text = "two"
        assert caller.look() == [] and caller.look() == []
    world.turn = hook
    assert caller.look() == []


def test_another_text_waits_for_its_item(caller: Caller, world: World) -> None:
    says(world, "one")
    caller.watch()
    world.later()
    world.text = "two"
    assert caller.look() == [] and caller.look() == []
    world.item(Kind.REPLY, "two")
    [line] = caller.look()
    assert '"two"' in line and "new items 33-48" in line
    assert caller.look() == []


def test_the_same_text_is_a_turn_only_with_a_reply_of_its_own(caller: Caller, world: World) -> None:
    says(world, LIMIT)
    caller.watch()
    world.later()
    world.item(Kind.PROMPT)
    world.item(Kind.TOOL)
    assert caller.look() == []
    world.later()
    world.item(Kind.REPLY, LIMIT)
    assert len(caller.look()) == 1
    world.later()
    assert caller.look() == []


def test_the_same_text_from_a_new_turn_end_is_told_once(caller: Caller, world: World) -> None:
    world.item(Kind.REPLY, "Done.")
    world.stop("Done.")
    caller.watch()
    for _ in range(2):
        world.later()
        world.stop("Done.")  # before its log says so
        assert len(caller.look()) == 1
        world.item(Kind.REPLY, "Done.")
        world.later()
        assert caller.look() == []


def test_a_limit_is_the_owners_and_its_text_told_once(caller: Caller, world: World) -> None:
    says(world, "one")
    caller.watch()
    world.later()
    world.state, world.attention = S.ERROR, True
    [line] = caller.look()
    assert "turn failed: an error · state=error" in line
    says(world, LIMIT)
    world.state = S.ERROR
    assert caller.look() == []  # that turn's words, a moment later
    for state in (S.IDLE, S.UNKNOWN, S.IDLE, S.BUSY, S.ERROR, S.BUSY, S.ERROR):  # tried again, failing the same way
        world.later()
        world.state, world.attention = state, state == S.ERROR
        assert caller.look() == []
    world.later()
    says(world, "Done now.")
    world.state, world.attention = S.IDLE, False
    [line] = caller.look()
    assert "finished a turn" in line and "Done now." in line
    world.later()
    world.state, world.attention = S.ERROR, True
    [line] = caller.look()  # after a turn that ended well, a failure is a new one
    assert "turn failed" in line


def test_a_failure_of_another_kind_is_told(caller: Caller, world: World) -> None:
    caller.watch()
    for kind, words in (("rate_limited", "it is rate limited"), ("login_required", "it is signed out")):
        world.later()
        error = TurnError(kind=kind, since=world.now)
        world.state, world.attention = S.ERROR, True
        world.pending = PendingAction(state=S.ERROR, detail="Slow down.", error=error)
        [line] = caller.look()
        assert f"turn failed: {words}" in line and "Slow down." in line


def test_words_before_a_dialog_are_not_a_finished_turn(caller: Caller, world: World) -> None:
    says(world, "one")
    caller.watch()
    world.later()
    world.state, world.attention = S.NEEDS_PERMISSION, True
    assert "needs the owner" in caller.look()[0]
    world.item(Kind.REPLY, "Let me run it")
    world.text = "Let me run it"
    assert caller.look() == []


def test_an_interrupted_turn_with_words_on_the_way_is_not_finished(caller: Caller, world: World) -> None:
    world.item(Kind.REPLY, "one")
    world.stop("one")
    caller.watch()
    world.later()
    world.state = S.BUSY
    assert caller.look() == []
    world.item(Kind.REPLY, "Reading the files first")
    world.state = S.IDLE  # Escape: no Stop
    assert caller.look() == [] and caller.look() == []


def test_another_log_starts_the_cursor_again_and_says_nothing(caller: Caller, world: World) -> None:
    for n in range(20):
        world.item(Kind.TOOL, str(n))
    says(world, LIMIT)
    says(world, LIMIT, log="rc")
    caller.watch()
    world.log = "rc"  # behind the cursor
    assert caller.look() == []
    world.later()
    says(world, "Back at it.")
    [line] = caller.look()
    assert "new items" not in line and "after=" not in line  # the cursor was the other log's
    world.later()
    says(world, "Done.")
    [line] = caller.look()
    assert "new items 65-96" in line and "after=64)" in line


def test_a_new_turn_in_a_new_log_is_told_without_a_range(caller: Caller, world: World) -> None:
    for n in range(20):
        world.item(Kind.REPLY, str(n))
    world.text = "19"
    caller.watch()
    world.later()
    world.log = "t2"  # /clear
    says(world, "Fresh start.")
    [line] = caller.look()
    assert "Fresh start." in line and "new items" not in line and "after=" not in line
    assert caller.look() == []


def test_a_session_with_no_log_and_no_turn_ends_goes_by_its_text(caller: Caller, world: World) -> None:
    world.capable, world.text = False, "one"
    caller.watch()
    assert caller.look() == []
    world.later()
    world.text = None
    assert caller.look() == []
    world.text = "two"
    assert len(caller.look()) == 1 and caller.look() == []


def test_a_log_that_cannot_be_read_now_is_waited_for(caller: Caller, world: World) -> None:
    says(world, "one")
    caller.watch()
    world.later()
    says(world, "two")
    world.log = None
    assert caller.look() == [] and caller.look() == []
    world.log = "t1"
    assert len(caller.look()) == 1


def test_a_reply_is_found_behind_many_items(caller: Caller, world: World) -> None:
    says(world, "one")
    caller.watch()
    world.later()
    says(world, "two")
    for n in range(PAGE * 3):
        world.item(Kind.TOOL, str(n))
    assert len(caller.look()) == 1 and caller.look() == []


def test_a_turn_end_newer_than_the_session_read_is_told_with_its_own_reply(caller: Caller, world: World) -> None:
    world.stop("one")
    caller.watch()
    world.later()
    world.turn = ("two", world.now.timestamp())  # it came between the two reads
    assert caller.look() == []
    world.text = "two"
    [line] = caller.look()
    assert '"two"' in line and caller.look() == []


def test_a_session_that_did_not_change_is_not_read_again(caller: Caller, world: World) -> None:
    says(world, "one")
    caller.watch()
    caller.look()
    reads = world.reads
    assert caller.look() == [] and world.reads == reads


# --- across restarts (the concierge keeps what it told; `watch_session` forgets its watches) ----


def test_restarts_with_the_reply_missing_then_back_tell_nothing(
    concierge: Callable[[], ConciergeService], world: World
) -> None:
    says(world, LIMIT)
    concierge().watch("w")
    for log in ("rc", "t1", "rc"):
        world.logs["rc"] = list(world.logs["t1"])
        world.later()
        service = concierge()
        world.log, world.text = None, None
        assert service.updates() == []
        world.log, world.text = log, LIMIT
        assert service.updates() == [] and service.updates() == []


@pytest.mark.parametrize("hooked", [True, False])
def test_a_turn_that_ended_while_it_was_down_is_told_once(
    concierge: Callable[[], ConciergeService], world: World, hooked: bool
) -> None:
    world.item(Kind.REPLY, "one")
    world.stop("one")
    service = concierge()
    service.watch("w")
    assert service.updates() == []
    world.later()
    world.item(Kind.PROMPT)
    world.item(Kind.REPLY, "two")  # no hook reached the daemon
    if not hooked:
        world.turn = None
    world.later()
    service = concierge()
    world.text = "one" if hooked else None  # the last its hooks said; or nothing read yet
    first = service.updates()
    if not hooked:
        assert first == []
        world.text = "two"
        first = service.updates()
    assert len(first) == 1 and '"two"' in first[0]
    assert service.updates() == [] and concierge().updates() == []


def test_a_turn_interrupted_before_the_restart_is_not_told_after_it(
    concierge: Callable[[], ConciergeService], world: World
) -> None:
    world.item(Kind.REPLY, "one")
    world.stop("one")
    service = concierge()
    service.watch("w")
    world.later()
    world.item(Kind.REPLY, "Reading the files first")
    assert service.updates() == []
    world.later()
    assert concierge().updates() == []


@pytest.mark.parametrize("timed", [True, False])
@pytest.mark.parametrize("by", [0, 40])  # its numbers come back lower (no approvals), or higher
@pytest.mark.parametrize("when", ["after", "during"])
def test_a_log_numbered_again_by_a_restart_is_told_from_its_own_place(
    concierge: Callable[[], ConciergeService], world: World, by: int, timed: bool, when: str
) -> None:
    world.numbering = "a"
    for text in ("zero", "one"):
        world.add(Kind.PROMPT, "x", timed)
        for _ in range(4):
            world.add(Kind.APPROVAL, "ls", timed)
        world.add(Kind.REPLY, text, timed)
        world.text = text
        if text == "zero":
            service = concierge()
            service.watch("w")
            world.later()
    assert len(service.updates()) == 1 and service.state.cursors["w"] == 12

    def turn(text: str) -> None:
        world.later()
        world.add(Kind.PROMPT, "x", timed)
        world.add(Kind.REPLY, text, timed)
        world.text = text

    world.later()
    if when == "during":
        turn("two")
        world.later()
    world.renumber(by, timed)
    service = concierge()
    if when == "after":
        assert service.updates() == [] and service.updates() == []
        turn("two")
    [line] = service.updates()
    latest = world.logs["t1"][-1].seq
    assert '"two"' in line and service.state.cursors["w"] == latest
    assert service.updates() == [] and concierge().updates() == []
    turn("three")
    [line] = service.updates()
    assert '"three"' in line and f"after={latest})" in line


def test_a_reply_of_a_machine_whose_clock_is_ahead_is_not_told_again_once_renumbered(
    concierge: Callable[[], ConciergeService], world: World
) -> None:
    world.numbering = "a"
    world.add(Kind.PROMPT, "x")
    world.item(Kind.REPLY, "one", at=world.now + timedelta(seconds=31))
    world.text = "one"
    concierge().watch("w")
    world.later(5)
    world.renumber(40)
    service = concierge()
    assert service.updates() == [] and service.updates() == []
    world.later()
    world.add(Kind.REPLY, "two")
    world.text = "two"
    [line] = service.updates()
    assert '"two"' in line


def test_a_log_not_read_back_yet_is_waited_for(concierge: Callable[[], ConciergeService], world: World) -> None:
    world.numbering = "a"
    world.add(Kind.REPLY, "one", False)
    world.text = "one"
    concierge().watch("w")
    kept, world.logs["t1"], world.numbering = world.logs["t1"], [], "b"
    service = concierge()
    assert service.updates() == []
    world.logs["t1"] = kept
    assert service.updates() == []
    world.add(Kind.REPLY, "two", False)
    world.text = "two"
    assert len(service.updates()) == 1


def test_the_place_is_found_far_back_in_a_log_numbered_again(
    concierge: Callable[[], ConciergeService], world: World
) -> None:
    world.numbering = "a"
    world.add(Kind.REPLY, "one", False)
    world.text = "one"
    concierge().watch("w")
    world.add(Kind.REPLY, "two", False)
    for _ in range(PAGE * 3):
        world.add(Kind.TOOL, "ls", False)
    world.text = "two"
    world.renumber(7, False)
    service = concierge()
    assert len(service.updates()) == 1 and service.updates() == []


@pytest.mark.parametrize("kept_end", [True, False])
def test_an_old_reply_is_not_told_again_by_a_later_turn_s_words(
    concierge: Callable[[], ConciergeService], world: World, kept_end: bool
) -> None:
    world.item(Kind.REPLY, "zero")
    world.stop("zero")
    service = concierge()
    service.watch("w")
    world.later()
    world.item(Kind.REPLY, "one")
    world.stop("one")
    assert len(service.updates()) == 1
    world.later()
    world.item(Kind.REPLY, "two")  # ended with the daemon down
    world.later()
    service = concierge()
    if not kept_end:
        world.turn = None
    [line] = service.updates()
    assert '"two"' in line
    world.later()
    world.item(Kind.REPLY, "Reading the files first")  # then interrupted: no Stop
    assert service.updates() == [] and service.updates() == []
    if kept_end:
        reads = world.reads
        assert service.updates() == [] and world.reads == reads  # nor looked at again and again
    world.later()
    world.item(Kind.REPLY, "three")
    world.stop("three")
    [line] = service.updates()
    assert '"three"' in line


def test_a_store_of_the_version_before_tells_nothing_by_itself(
    concierge: Callable[[], ConciergeService], world: World
) -> None:
    says(world, LIMIT)
    service = concierge()
    service.watch("w")
    path = service.store.path  # type: ignore[attr-defined]
    data = json.loads(path.read_text())
    del data["told"]
    data["cursors"]["w"] = 30000  # another log's
    path.write_text(json.dumps(data))
    service = concierge()
    assert service.updates() == []
    world.later()
    says(world, "Done.")
    [line] = service.updates()
    assert '"Done."' in line


def test_the_version_before_reads_the_store_and_a_bad_entry_goes_alone(
    concierge: Callable[[], ConciergeService], world: World
) -> None:
    says(world, "one")
    service = concierge()
    service.state.session_id = "c"
    service.watch("w")
    path = service.store.path  # type: ignore[attr-defined]
    data = json.loads(path.read_text())
    # What that version's `load` does with each.
    assert data["session_id"] == "c" and list(data["watched"]) == ["w"]
    assert {k: int(v) for k, v in data["cursors"].items()} == {"w": 32}
    assert all(isinstance(v, int) for v in data["cursors"].values())
    assert {k: list(v) for k, v in data["seen"].items()}["w"][0] == "idle"

    good = data["told"]["w"]
    data["told"] = {"w": good, "x": 3, "y": {"seq": "?"}}
    path.write_text(json.dumps(data))
    state = concierge().state
    assert (state.session_id, state.watched, state.cursors) == ("c", ["w"], {"w": 32})
    assert state.told["w"] == good and "x" not in state.told and Told.load(state.told["y"]) is None
    service = concierge()
    service.unwatch("w")
    assert "w" not in concierge().state.told


# --- where a turn end comes from --------------------------------------------------------------


def test_a_turn_end_is_kept_with_its_reply_and_a_resync_is_none(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app()
    sessions, directory = app.state.sessions, app.state.directory
    sid = sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker")).id
    now = [1000.0]
    monkeypatch.setattr("muxtower.hooks.events.time.time", lambda: now[0])
    live = sessions.live_of(sid)
    assert directory.replied(sid) is None and directory.replied("elsewhere") is None

    def hook(name: str, **fields: Any) -> None:
        live.hook = apply_event(live.hook, HookEvent(hook_event_name=name, **fields))
        live.said(live.hook)

    hook("Stop", last_assistant_message="one")
    assert directory.replied(sid) == ("one", 1000.0)
    now[0] = 2000.0
    for name in ("UserPromptSubmit", "StopFailure", "Stop"):  # none of them brings a reply
        hook(name)
        assert directory.replied(sid) == ("one", 1000.0)
    assert live.hook is not None
    kept = HookState.load(live.hook.dump())
    assert (kept.last_message, kept.replied_at) == ("one", 1000.0)

    ended = LinkedEvent(LinkedKind.TURN_ENDED, last_message="two")
    sessions.apply_linked(sid, ended, resync=True)  # what its server said before the link was up
    assert directory.replied(sid) == ("two", 1000.0)
    sessions.apply_linked(sid, ended)
    assert directory.replied(sid) == ("two", 2000.0)
