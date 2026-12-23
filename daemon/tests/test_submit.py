"""A typed message is sent, or said not to be: proof from the agent's hook or its input box, one more Enter while
the box still holds exactly that message, then "typed but not sent" (`terminal/submit.py`). Time is a fake clock."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.nodes.protocol import METHODS, PROTOCOL, supports
from muxtower.runtimes.models import APPROVABLE_STATES
from muxtower.runtimes.spec import load_runtimes
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_nodes import nodes

PNG = {
    "media_type": "image/png",
    "data": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
}
RULE = "─" * 60
CJK = (
    "请帮我检查一下这个项目里面的发送逻辑是否正确，尤其是长消息在终端里面输入之后有没有被正确提交，如果没有请告诉我原因"
)
ASCII = "Please check whether the upload handler retries a failed chunk, and add a test for the case where it gives up"


def box(*lines: str, footer: str = "  ⏵⏵ bypass permissions on (shift+tab to cycle)") -> str:
    """Claude Code's screen with its input box at the bottom holding these lines (continued ones indented)."""
    typed = "\n".join(["❯ " + lines[0], *("  " + line for line in lines[1:])])
    return f"● Done: the tests pass.\n\n{RULE}\n{typed}\n{RULE}\n{footer}\n"


def wrapped(text: str, width: int) -> list[str]:
    return [text[i : i + width] for i in range(0, len(text), width)]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(app: FastAPI) -> Clock:
    fake = Clock()
    app.state.terminal.submits.clock = fake
    return fake


def launch(
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    runtime: str = "claude-code",
) -> tuple[str, FakePane]:
    created = client.post("/v1/sessions", json={"runtime": runtime, "cwd": str(tmp_path)}, headers=auth)
    assert created.status_code == 201, created.text
    pane = next(iter(tmux.panes.values()))
    pane.screen = box("")
    return created.json()["id"], pane


def send(client: TestClient, auth: dict[str, str], sid: str, text: str, **extra: object) -> None:
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": text, "enter": True, **extra}, headers=auth)
    assert res.status_code == 204, res.text


def after(app: FastAPI, clock: Clock, seconds: float) -> None:
    clock.now += seconds
    app.state.monitor.tick()  # the capture loop's tick, then the checks after it


def given_up(app: FastAPI, clock: Clock) -> None:
    """Claude Code's Enter pressed again twice (after 1.5 s, then 2 s), and 4 s more."""
    for seconds in (1.6, 2.1, 4.1):
        after(app, clock, seconds)


def unsent(client: TestClient, auth: dict[str, str], sid: str) -> dict[str, str] | None:
    found: dict[str, str] | None = client.get(f"/v1/sessions/{sid}", headers=auth).json()["unsent"]
    return found


@pytest.mark.parametrize("text", [CJK, ASCII])
def test_a_long_message_whose_enter_was_taken_gets_nothing_more(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock, text: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, text)
    pane.screen = box("")  # sent: the box is empty again
    for _ in range(5):
        after(app, clock, 1.0)
    assert pane.sent == [("paste" if text is CJK else "text", text), ("key", "Enter")]
    assert unsent(client, auth, sid) is None


def test_the_agents_hook_is_proof_enough(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, CJK)
    pane.screen = box(*wrapped(CJK, 40))  # an old screen, not read again since (the agent took it)
    hook = {"Authorization": f"Bearer {pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": sid}
    assert client.post("/v1/hooks/claude-code", json={"hook_event_name": "UserPromptSubmit"}, headers=hook).is_success
    after(app, clock, 5.0)
    assert pane.sent == [("paste", CJK), ("key", "Enter")]


@pytest.mark.parametrize("text", [CJK, ASCII])
def test_a_swallowed_enter_is_pressed_once_more(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock, text: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, text)
    # The Enter came in the same read as the text: taken for a paste, a new line in the box (wrapped, indented).
    pane.screen = box(*wrapped(text, 44), "")
    kind = "paste" if text is CJK else "text"
    after(app, clock, 1.0)
    assert pane.sent == [(kind, text), ("key", "Enter")]  # not yet: proof may still come
    after(app, clock, 0.6)
    assert pane.sent == [(kind, text), ("key", "Enter"), ("key", "Enter")]
    pane.screen = box("")
    for _ in range(4):
        after(app, clock, 1.0)
    assert pane.sent[2:] == [("key", "Enter")] and unsent(client, auth, sid) is None


def test_a_box_holding_anything_else_is_left_alone(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, ASCII)
    pane.screen = box("half a draft " + ASCII[:40], ASCII[40:])  # typed in the terminal at the same moment
    for _ in range(6):
        after(app, clock, 1.0)
    assert pane.sent == [("text", ASCII), ("key", "Enter")] and unsent(client, auth, sid) is None
    pane.screen = box("")
    send(client, auth, sid, CJK)
    pane.screen = "Do you want to proceed?\n❯ 1. Yes\n  2. No\n\nEsc to cancel\n"  # no box: a dialog came up
    for _ in range(6):
        after(app, clock, 1.0)
    assert pane.sent[2:] == [("paste", CJK), ("key", "Enter")] and unsent(client, auth, sid) is None


def test_nothing_is_typed_into_a_box_that_holds_text(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    """Typed after it, a message would join it: a "/rename" whose Enter was lost took a teammate's task as its
    argument. Refused instead; a task stays held and is tried again."""
    sid, pane = launch(client, auth, tmux, tmp_path)
    pane.screen = box("/rename build-check")
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": ASCII, "enter": True}, headers=auth)
    assert res.status_code == 409 and "already holds text" in res.json()["detail"] and pane.sent == []
    assert client.post(f"/v1/sessions/{sid}/input", json={"key": "C-u"}, headers=auth).status_code == 204  # keys go

    # Empty, or showing only a faint placeholder or suggestion (Claude Code 2.1.341 draws `\x1b[2m…`; 2.1.347+
    # puts an inverse-video cursor on its first character before combined dim `\x1b[0;2m…`): typed into.
    faint_lines = (
        '\x1b[39m❯\u00a0 \x1b[2mTry "fix lint errors"\x1b[0m',
        "\x1b[39m❯\u00a0 \x1b[2madd a test\x1b[0m",
        "\x1b[39m❯\u00a0\x1b[7m帮\x1b[0;2m我补充一下这个模块的单元测试\x1b[0m",
        "\x1b[39m❯\u00a0\x1b[7my\x1b[0;2mes, open it\x1b[0m",
        "\x1b[39m❯\u00a0\x1b[7m🛠️\x1b[0;2m fix build\x1b[0m",
        "\x1b[39m❯\u00a0\x1b[7ma\x1b[0;2muto\x1b[0m",  # matches a word in the footer below; box line still wins
    )
    for faint in faint_lines:
        pane.ansi = f"● Done.\n\n{RULE}\n{faint}\n{RULE}\n  ⏵⏵ auto mode on (shift+tab to cycle)\n"
        send(client, auth, sid, CJK)
    assert pane.sent[1:] == [("paste", CJK), ("key", "Enter")] * len(faint_lines)
    # Typed text, even with an inverse cursor on its first character, extended colour codes containing "2", or a
    # trailing faint hint after typed words, is never treated as an empty box.
    typed_lines = (
        "\x1b[39m❯\u00a0 typed by someone",
        "\x1b[39m❯\u00a0\x1b[7mt\x1b[0myped with cursor on first char",
        "\x1b[39m❯\u00a0\x1b[38;2;200;200;200mtruecolor typed text\x1b[0m",
        "\x1b[39m❯\u00a0\x1b[38;5;2mgreen typed text\x1b[0m",
        "\x1b[39m❯\u00a0/rename \x1b[2m[name]\x1b[0m",
    )
    sent = pane.sent.copy()
    for typed_line in typed_lines:
        pane.ansi = f"● Done.\n\n{RULE}\n{typed_line}\n{RULE}\n  ⏵⏵ bypass permissions on\n"
        res = client.post(f"/v1/sessions/{sid}/input", json={"text": CJK, "enter": True}, headers=auth)
        assert res.status_code == 409 and pane.sent == sent, typed_line


def test_codex_tells_its_placeholder_from_typed_text(app: FastAPI) -> None:
    codex = app.state.sessions.runtimes["codex"]
    footer = "\n\n  gpt-5.5 default · ~/projects/web\n"
    assert codex.typed_text("\x1b[1m›\x1b[0m \x1b[2mAsk Codex to do anything\x1b[0m" + footer) == ""
    assert codex.typed_text("\x1b[1m›\x1b[0m \x1b[7mA\x1b[0;2msk Codex to do anything\x1b[0m" + footer) == ""
    assert codex.typed_text("\x1b[1m›\x1b[0m \x1b[7mh\x1b[0mello there" + footer) == "hello there"
    assert codex.typed_text("\x1b[1m›\x1b[0m \x1b[38;2;200;200;200mhello there\x1b[0m" + footer) == "hello there"
    assert codex.typed_text("\x1b[1m›\x1b[0m hello there" + footer) == "hello there"
    assert codex.typed_text("›\x1b[2mAsk anything\x1b[0m" + footer) == ""
    assert codex.typed_text("› \x1b[38;5;7;7me\u0301\x1b[27;38;2;7;2;0;2mdit\x1b[0m" + footer) == ""
    assert codex.typed_text("› \x1b[2mAsk\x1b[0m me" + footer) == "Ask me"
    assert codex.typed_text("› \x1b[7mA\x1b[0;2m" + footer) == "A"
    assert codex.typed_text("› \x1b[2mAsk\x1b[0m\n  draft" + footer) == "Ask\n  draft"


def test_still_there_it_is_typed_but_not_sent_and_send_presses_enter_alone(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, CJK)
    pane.screen = box(*wrapped(CJK, 30), "")
    after(app, clock, 1.6)  # one more Enter
    after(app, clock, 2.1)  # and another
    after(app, clock, 3.9)
    assert unsent(client, auth, sid) is None  # its own wait first, twice as long
    after(app, clock, 0.2)
    said = unsent(client, auth, sid)
    assert said is not None and said["id"]
    after(app, clock, 30.0)
    assert pane.sent == [("paste", CJK), *[("key", "Enter")] * 3]  # nothing more on its own

    url = f"/v1/sessions/{sid}/unsent"
    assert client.post(f"{url}/not-that-one/send", headers=auth).status_code == 404
    assert client.post(f"{url}/{said['id']}/send", headers=auth).status_code == 204
    assert pane.sent[4:] == [("key", "Enter")] and unsent(client, auth, sid) is None
    pane.screen = box("")
    after(app, clock, 3.0)
    assert unsent(client, auth, sid) is None and pane.sent[5:] == []


def test_the_owners_send_refuses_a_box_that_changed_and_the_notice_goes_with_it(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, ASCII)
    pane.screen = box(*wrapped(ASCII, 50))
    given_up(app, clock)
    said = unsent(client, auth, sid)
    assert said is not None
    pane.screen = box(*wrapped(ASCII, 50), "and one more thing")  # edited in the terminal meanwhile
    assert client.post(f"/v1/sessions/{sid}/unsent/{said['id']}/send", headers=auth).status_code == 409
    assert pane.sent == [("text", ASCII), *[("key", "Enter")] * 3] and unsent(client, auth, sid) is None

    # Sent from the terminal: the notice goes at the next capture. Dismissed: it goes, the box left as it is.
    pane.screen = box("")
    send(client, auth, sid, CJK)
    pane.screen = box(*wrapped(CJK, 50))
    given_up(app, clock)
    assert unsent(client, auth, sid) is not None
    pane.screen = box("")
    after(app, clock, 1.0)
    assert unsent(client, auth, sid) is None
    send(client, auth, sid, CJK)
    pane.screen = box(*wrapped(CJK, 50))
    given_up(app, clock)
    said = unsent(client, auth, sid)
    assert said is not None
    assert client.delete(f"/v1/sessions/{sid}/unsent/{said['id']}", headers=auth).status_code == 204
    assert unsent(client, auth, sid) is None and pane.sent[-1] == ("key", "Enter") and len(pane.sent) == 12


def test_pictures_ahead_of_the_words_count_as_the_same_message(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("muxtower.terminal.service.PASTE_SECONDS", 0)
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, ASCII, images=[PNG])
    pane.screen = box("[Image #3] " + ASCII[:50], ASCII[50:])
    after(app, clock, 1.6)
    assert pane.sent[-2:] == [("key", "Enter"), ("key", "Enter")]


def test_a_runtime_without_submit_signals_is_typed_into_as_before(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    pane = tmux.add_pane("default", "work", "opencode")
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    assert app.state.sessions.runtimes["opencode"].config.submit is None
    send(client, auth, sid, ASCII)
    pane.screen = box(ASCII)  # whatever it shows, nothing is checked
    for _ in range(6):
        after(app, clock, 1.0)
    assert pane.sent == [("text", ASCII), ("key", "Enter")] and unsent(client, auth, sid) is None


def test_codex_has_its_own_box_and_wait(app: FastAPI) -> None:
    codex = app.state.sessions.runtimes["codex"]
    screen = f"• Ran the tests\n\n› {CJK[:40]}\n  {CJK[40:]}\n\n  gpt-5.5 default · ~/projects/web\n"
    assert codex.typed_in(screen).replace("\n  ", "") == CJK
    assert codex.typed_in("› Ask Codex to do anything\n\n  ? for shortcuts\n") == "Ask Codex to do anything"
    assert codex.typed_in("› 1. Yes, proceed\n  2. No\n") is None  # a choice, not its composer
    assert codex.config.submit.retry_after > app.state.sessions.runtimes["claude-code"].config.submit.retry_after


def test_an_owners_copy_without_submit_takes_the_shipped_one_and_a_bad_one_turns_only_it_off(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "claude-code.toml").write_text('name = "claude-code"\nbinary = "claude"\n')  # an old copy
    (tmp_path / "codex.toml").write_text(
        'replace = true\nname = "codex"\nbinary = "codex"\n[submit]\nbox = "(unclosed"\n'
    )  # replacing; an overlay keeps the shipped [submit] (D6)
    runtimes = load_runtimes(tmp_path)
    claude = runtimes["claude-code"].config.submit
    assert claude is not None and claude.hook_events == ["UserPromptSubmit"]
    assert runtimes["codex"].config.submit is None and runtimes["codex"].source.startswith("user")
    assert "ignoring [submit] in runtime file codex.toml" in caplog.text


def test_the_owners_answer_goes_to_its_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub, source, _ = nodes(tmp_path)
    hub.claim("mac")
    asked: list[tuple[str, str, object]] = []
    monkeypatch.setattr(source, "_call", lambda sid, method, params=None, *_: asked.append((sid, method, params)))
    source.resolve_unsent("mac~a1", "u1", send=True)
    assert asked == [("mac~a1", "resolve_unsent", {"unsent_id": "u1", "send": True})]
    assert "resolve_unsent" in METHODS and not supports(4, "resolve_unsent") and supports(PROTOCOL, "resolve_unsent")


CODEX_DIALOGS = ["CODEX_QUESTION", "CODEX_COMMAND", "CODEX_PLAN", "CODEX_EDITS", "CODEX_FIRST_SIGN_IN", "CODEX_TRUST"]


@pytest.mark.parametrize("name", CODEX_DIALOGS)
def test_a_past_codex_message_above_a_dialog_is_no_box(app: FastAPI, name: str) -> None:
    """Codex draws past messages with "›" too: above a question's indented "› 1." choices it is no composer, else
    one more Enter would answer the question for the owner, and a send would be refused for nothing."""
    codex = app.state.sessions.runtimes["codex"]
    assert codex.typed_in("› Plan the launch\n\n• Reading files\n\n" + getattr(screens, name)) is None


def test_no_claude_dialog_reads_as_a_box_holding_a_past_message(app: FastAPI) -> None:
    claude = app.state.sessions.runtimes["claude-code"]
    for name in dir(screens):
        screen = getattr(screens, name)
        if name.startswith("_") or name.startswith("CODEX") or not isinstance(screen, str):
            continue
        typed = claude.typed_in("❯ Plan the launch\n\n● Reading files\n\n" + screen)
        assert typed is None or "Plan the launch" not in typed, name
        if claude.classify(screen).state in APPROVABLE_STATES and typed is not None:
            assert not typed.strip(), name  # only an empty box under a panel (a tip) shows with a dialog


def test_claudes_queued_hint_is_an_empty_box(app: FastAPI) -> None:
    """With messages queued, the empty box says "Press up to edit queued messages" (`send_queued.box_empty`): a
    message may still be typed in there."""
    claude = app.state.sessions.runtimes["claude-code"]
    hint = f"● Working.\n{RULE}\n\x1b[39m❯ Press up to edit queued messages\n{RULE}\n  esc to interrupt\n"
    assert claude.typed_text(hint) == ""
    longer = hint.replace("queued messages", "queued messages later")
    assert claude.typed_text(longer) == "Press up to edit queued messages later"
    assert claude.typed_text(hint.replace("Press up to edit queued messages", "fix the tests")) == "fix the tests"


@pytest.fixture
def no_paste_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("muxtower.terminal.service.PASTE_SECONDS", 0)


@pytest.mark.usefixtures("no_paste_wait")
@pytest.mark.parametrize("count", [1, 2])
def test_codex_image_draft_retries(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock, count: int
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "codex")
    send(client, auth, sid, "请检查图表", images=[PNG] * count)
    pane.screen = screens.CODEX_IMAGE_DRAFT
    if count == 2:
        pane.screen = pane.screen.replace("[Image #1]", "[Image #1] [Image #2]").replace("\n  labels on mobile", "")
    original = pane.sent.copy()
    assert original[-1] == ("key", "Enter")
    blocked = client.post(f"/v1/sessions/{sid}/input", json={"text": "Next task", "enter": True}, headers=auth)
    assert blocked.status_code == 409 and "already holds text" in blocked.json()["detail"]
    after(app, clock, 2)
    assert pane.sent == original
    after(app, clock, 0.6)
    assert pane.sent == [*original, ("key", "Enter")]
    if count == 2:
        pane.screen = "› [Image #1] [Image #2] 请检查图表\n\n›\n\n  ? for shortcuts"
        after(app, clock, 3)
        assert unsent(client, auth, sid) is None and pane.sent == [*original, ("key", "Enter")]
        return
    # Its Enters became newlines. The status now fits on one line.
    pane.screen = pane.screen.replace("图表\n", "图表\n\n").replace("\n  labels on mobile", "")
    assert app.state.terminal.box_taken(sid)
    after(app, clock, 3)
    assert pane.sent == [*original, *[("key", "Enter")] * 2]
    after(app, clock, 5.1)
    said = unsent(client, auth, sid)
    assert said is not None
    after(app, clock, 3)
    pane.screen = pane.screen.replace("图表", "标题")
    assert client.post(f"/v1/sessions/{sid}/unsent/{said['id']}/send", headers=auth).status_code == 409
    assert pane.sent == [*original, *[("key", "Enter")] * 2]


def test_codex_image_box_with_wrapped_footer_blocks_a_second_message(app: FastAPI) -> None:
    codex = app.state.sessions.runtimes["codex"]
    assert codex.typed_text(screens.CODEX_IMAGE_DRAFT) == "[Image #1] 请检查图表"
    styled = screens.CODEX_IMAGE_DRAFT.replace("› [Image", "› \x1b[7m[\x1b[0;2mImage")
    styled = styled.replace("图表\n", "图表\x1b[0m\n\n")
    assert codex.typed_text(styled) == "[Image #1] 请检查图表"
    assert codex.typed_in(f"› old message\n\n\n\n{RULE}\n  model\n  status\n  warning") is None
    assert codex.typed_in("› old message\n\n  one\n  two\n  three\n  four\n  five") is None


@pytest.mark.usefixtures("no_paste_wait")
@pytest.mark.parametrize("case", ["changed", "extra", "missing", "dialog", "history", "hook", "image-only"])
def test_codex_image_never_retries_without_matching_words_and_images(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock, case: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "codex")
    send(client, auth, sid, "" if case == "image-only" else "请检查图表", images=[PNG])
    original = pane.sent.copy()
    draft = screens.CODEX_IMAGE_DRAFT.replace("\n  labels on mobile", "")
    pane.screen = {
        "changed": draft.replace("图表", "标题"),
        "extra": draft.replace("[Image #1]", "[Image #1] [Image #2]"),
        "missing": draft.replace("[Image #1] ", ""),
        "dialog": "› [Image #1] 请检查图表\n\n  › 1. Yes\n    2. No",
        "history": "› [Image #1] 请检查图表\n\n›\n\n  ? for shortcuts",
        "hook": draft,
        "image-only": draft.replace(" 请检查图表", ""),
    }[case]
    if case == "hook":
        app.state.terminal.submits.submitted(sid)
    if case == "history":
        assert not app.state.terminal.box_taken(sid)
    after(app, clock, 3)
    after(app, clock, 3)
    assert pane.sent == original and unsent(client, auth, sid) is None


def agy_box(
    *lines: str, footer: str = "? for shortcuts                                 plan · Gemini Neon · high"
) -> str:
    typed = "\n".join(["> " + lines[0], *("  " + line for line in lines[1:])])
    return f"Previous reply.\n\n{RULE}\n{typed}\n{RULE}\n{footer}\n"


def test_agy_placeholder_vs_typed_and_swallowed_enter_retry(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    agy = app.state.sessions.runtimes["antigravity"]
    # Real agy 1.6.1 empty box renders SGR 90 gray mode hint after "> ".
    empty_ansi = (
        f"\x1b[90m{RULE}\x1b[39m\n"
        "\x1b[94m>\x1b[39m \x1b[90mPlan mode: research & plan only (shift+tab to cycle)\x1b[39m\n"
        f"\x1b[90m{RULE}\x1b[39m\n"
        "? for shortcuts                                 plan · Gemini Neon · high\n"
    )
    assert agy.typed_text(empty_ansi) == ""
    typed_ansi = (
        f"\x1b[90m{RULE}\x1b[39m\n"
        "\x1b[94m>\x1b[39m hello world\n"
        f"\x1b[90m{RULE}\x1b[39m\n"
        "                                                plan · Gemini Neon · high\n"
    )
    assert agy.typed_text(typed_ansi) == "hello world"
    # Task tray horizontal rule below the box still extracts typed text cleanly.
    tray = f"{RULE}\n> hello world\n{RULE}\n  ● [12:34:56] pytest running\n{RULE}\n? for shortcuts\n"
    assert agy.typed_text(tray) == "hello world"

    # An Enter swallowed is pressed once more. PreInvocation comes before every model call, so it proves nothing.
    assert not agy.config.submit.hook_events
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    pane.screen = agy_box("")
    send(client, auth, sid, CJK)
    pane.screen = agy_box(*wrapped(CJK, 36))
    after(app, clock, 1.0)
    assert pane.sent == [("paste", CJK), ("key", "Enter")]
    after(app, clock, 0.6)
    assert pane.sent == [("paste", CJK), ("key", "Enter"), ("key", "Enter")]
    # Clearing the box proves it went.
    pane.screen = agy_box("")
    after(app, clock, 2.5)
    assert unsent(client, auth, sid) is None


def test_agy_submit_box_ignores_earlier_scrollback_prompt(app: FastAPI) -> None:
    """An earlier user prompt (`─{8,}\\n> ...`) followed by a reply without a full-width rule must never
    be mistaken for a draft typed inside the active input box at the bottom."""
    agy = app.state.sessions.runtimes["antigravity"]
    earlier = (
        f"{RULE}\n"
        "> 你可以查到 micro center 这个显卡的价格吗\n\n"
        "○ Thought for 6.8s\n"
        "  查到了：\n"
        "  ──────\n"
        "   SKU │ Price\n"
        "  ─────┼──────\n"
        "   900399 │ $13,499.99\n\n"
    )
    # Empty bottom box -> must report "" (not the earlier prompt + reply!).
    assert agy.typed_text(f"{earlier}{RULE}\n> \n{RULE}\n? for shortcuts\n") == ""
    # Wrapped multi-line draft in the bottom box -> must extract ONLY the bottom draft.
    assert (
        agy.typed_text(f"{earlier}{RULE}\n> 这两个有什么区别\n  继续说明\n{RULE}\n? for shortcuts\n")
        == "这两个有什么区别\n  继续说明"
    )
    # Empty bottom box with a task tray below it -> must still report "".
    assert (
        agy.typed_text(f"{earlier}{RULE}\n> \n{RULE}\n  ● [12:34:56] pytest running\n{RULE}\n? for shortcuts\n") == ""
    )
    # Completions below the bottom box -> must still extract the bottom box's `/model`.
    assert (
        agy.typed_text(
            f"{earlier}{RULE}\n> /mo\n{RULE}\n> /model  Switch model\n  ↑/↓ Navigate · enter Select · tab Complete\n"
        )
        == "/mo"
    )
    # Active approval dialog below the bottom box -> must report None (no submittable box).
    assert (
        agy.typed_text(
            f"{earlier}{RULE}\n> \n{RULE}\n  Run this command?\n  > 1. Yes\n    2. No\n  ↑/↓ Navigate · enter Select\n"
        )
        is None
    )


def test_is_faint_allows_trailing_spaces_after_sgr_reset() -> None:
    from muxtower.runtimes.faint import is_faint

    assert is_faint("\x1b[2mAsk Codex to do anything\x1b[0m          ")
    assert is_faint("\x1b[7mA\x1b[0;2msk Codex\x1b[0m   ")
    assert not is_faint("\x1b[2mAsk\x1b[0m typed")
    assert not is_faint("\x1b[0m      ")
    assert not is_faint("\x1b[7mA\x1b[0m   ")
