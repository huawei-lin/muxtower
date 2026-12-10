"""Unit and API tests for per-session side chat (`side_chat/`)."""

from __future__ import annotations

import sys
import threading
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from muxtower.agents.account_models import AccountBinding
from muxtower.app import create_app
from muxtower.config import load_settings
from muxtower.errors import Conflict, Unavailable
from muxtower.nodes.source import NodeOutdated
from muxtower.runtimes.spec import RuntimeConfig, SideChatConfig, load_runtimes
from muxtower.sessions.models import ConversationItem, ConversationItemKind, CreateSession
from muxtower.side_chat.cli import CliSideChatRunner, SideChatCommandFailed
from muxtower.side_chat.context import build_payload, format_history, format_session_context
from muxtower.side_chat.models import AskSideChat, SideChatMessage, SideChatRole
from muxtower.side_chat.service import SideChatService
from tests.fakes import FakeTmux


class FakeRunner:
    def __init__(self, reply: str = "Side-chat answer.", error: Exception | None = None) -> None:
        self.reply = reply
        self.error = error
        self.calls: list[tuple[str, str, str, AccountBinding | None]] = []
        self.meta: list[tuple[Path | None, str | None]] = []

    def ask(
        self,
        runtime: RuntimeConfig,
        instructions: str,
        payload: str,
        *,
        account: AccountBinding | None = None,
        cwd: Path | None = None,
        agent_id: str | None = None,
    ) -> str:
        self.calls.append((runtime.name, instructions, payload, account))
        self.meta.append((cwd, agent_id))
        if self.error is not None:
            raise self.error
        return self.reply


def test_shipped_runtimes_configure_side_chat(tmp_path: Path) -> None:
    runtimes = load_runtimes(tmp_path / "none")
    for name in ("claude-code", "codex", "antigravity"):
        cfg = runtimes[name].config
        assert cfg.side_chat is not None, f"{name} should define [side_chat]"
        assert cfg.side_chat.args
    for name in ("claude-code", "codex"):
        fork_args = runtimes[name].config.side_chat.fork_args  # type: ignore[union-attr]
        assert fork_args
        assert any("{agent_id}" in arg for arg in fork_args)


def test_context_and_payload_builder() -> None:
    items = [
        ConversationItem(seq=1, kind=ConversationItemKind.PROMPT, text="Fix the retry loop"),
        ConversationItem(seq=2, kind=ConversationItemKind.TOOL, tool_name="Read", description="read retry.py"),
        ConversationItem(seq=3, kind=ConversationItemKind.REPLY, text="Added exponential backoff."),
    ]
    ctx = format_session_context(items, screen="\x1b[31mignored screen\x1b[0m")
    assert "User:\nFix the retry loop" in ctx
    assert "[Tool] read retry.py" in ctx
    assert "Assistant:\nAdded exponential backoff." in ctx
    assert "ignored screen" not in ctx

    # Falls back to ANSI-stripped screen when there are no conversation items.
    fallback = format_session_context([], screen="\x1b[32mhello\x1b[0m world")
    assert fallback == "hello world"

    now = datetime.now(UTC)
    history = [
        SideChatMessage(
            id="sc_1", role=SideChatRole.USER, content="What is backoff?", quote="exponential backoff", created_at=now
        ),
        SideChatMessage(id="sc_2", role=SideChatRole.ASSISTANT, content="Waiting longer each retry.", created_at=now),
    ]
    formatted = format_history(history)
    assert "> exponential backoff" in formatted
    assert "Waiting longer each retry." in formatted

    payload = build_payload(
        session_name="Plan the launch",
        context=ctx,
        history=history,
        quote="backoff",
        question="Why exponential?",
    )
    assert "<session_name>\nPlan the launch\n</session_name>" in payload
    assert "<session_context>" in payload
    assert "<side_chat_history>" in payload
    assert "<selected_excerpt>\nbackoff\n</selected_excerpt>" in payload
    assert "<question>\nWhy exponential?\n</question>" in payload


def test_cli_runner_stdin_stdout_strips_env_and_applies_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMUX", f"{tmp_path}/tmux,1,0")
    monkeypatch.setenv("MUXTOWER_SESSION_ID", "s-live")
    script = tmp_path / "echo_agent.py"
    script.write_text(
        "import json, os, sys\n"
        "data = {\n"
        "  'argv': sys.argv[1:],\n"
        "  'stdin': sys.stdin.read(),\n"
        "  'has_tmux': 'TMUX' in os.environ,\n"
        "  'has_mux': 'MUXTOWER_SESSION_ID' in os.environ,\n"
        "  'home': os.environ.get('AGENT_HOME'),\n"
        "}\n"
        "print(json.dumps(data))\n",
        encoding="utf-8",
    )
    runtime = RuntimeConfig(
        name="custom-stdin",
        binary=sys.executable,
        account_home_env="AGENT_HOME",
        account_default_folder=".agent",
        login_command="agent login",
        login_check="codex",
        side_chat=SideChatConfig(
            args=[str(script), "--sys", "{instructions}"],
            input="stdin",
            output="stdout",
        ),
    )
    runner = CliSideChatRunner(tmp_path / "runs")
    account = AccountBinding(id="work", runtime="custom-stdin", label="Work", root=tmp_path / "acct-home")
    out = runner.ask(runtime, "Be concise.", "Hello payload", account=account)
    assert '"has_tmux": false' in out
    assert '"has_mux": false' in out
    assert '"stdin": "Hello payload"' in out
    assert '"--sys", "Be concise."' in out
    assert str(tmp_path / "acct-home") in out


def test_cli_runner_file_output_and_arg_input(tmp_path: Path) -> None:
    file_script = tmp_path / "file_agent.py"
    file_script.write_text(
        "import pathlib, sys\n"
        "out = pathlib.Path(sys.argv[1])\n"
        "out.write_text('From file: ' + sys.stdin.read().strip(), encoding='utf-8')\n"
        "print('noisy stdout ignored when file exists')\n",
        encoding="utf-8",
    )
    file_runtime = RuntimeConfig(
        name="custom-file",
        binary=sys.executable,
        side_chat=SideChatConfig(args=[str(file_script), "{output_file}"], input="stdin", output="file"),
    )
    runner = CliSideChatRunner(tmp_path / "runs")
    assert runner.ask(file_runtime, "Inst", "Question body") == "From file: Question body"

    arg_script = tmp_path / "arg_agent.py"
    arg_script.write_text("import sys\nprint(sys.argv[1])\n", encoding="utf-8")
    arg_runtime = RuntimeConfig(
        name="custom-arg",
        binary=sys.executable,
        side_chat=SideChatConfig(args=[str(arg_script), "-p={prompt}"], input="arg", output="stdout"),
    )
    reply = runner.ask(arg_runtime, "Sys rules", "User question")
    assert reply == "-p=Sys rules\n\nUser question"


def test_cli_runner_errors(tmp_path: Path) -> None:
    runner = CliSideChatRunner(tmp_path / "runs")

    unconfigured = RuntimeConfig(name="plain", binary=sys.executable, side_chat=None)
    with pytest.raises(Conflict):
        runner.ask(unconfigured, "Inst", "Q")

    missing = RuntimeConfig(
        name="missing",
        binary="/nonexistent/muxtower-no-such-binary",
        side_chat=SideChatConfig(args=["-p"]),
    )
    with pytest.raises(Unavailable, match="not installed"):
        runner.ask(missing, "Inst", "Q")

    failing = RuntimeConfig(
        name="failing",
        binary=sys.executable,
        side_chat=SideChatConfig(args=["-c", "import sys; sys.stderr.write('boom\\n'); sys.exit(2)"]),
    )
    with pytest.raises(Unavailable, match="boom"):
        runner.ask(failing, "Inst", "Q")

    empty = RuntimeConfig(
        name="empty",
        binary=sys.executable,
        side_chat=SideChatConfig(args=["-c", "pass"]),
    )
    with pytest.raises(Unavailable, match="empty reply"):
        runner.ask(empty, "Inst", "Q")


def _make_side_chat_app(tmp_path: Path, tmux: FakeTmux, runner: FakeRunner) -> tuple[Any, TestClient, dict[str, str]]:
    settings = load_settings(
        config_file=tmp_path / "none.toml",
        env={},
        overrides={"state_dir": tmp_path / "state", "config_dir": tmp_path / "config", "serve_ui": False},
    )
    app = create_app(settings, tmux=tmux, run_loops=False, side_chat_runner=runner)
    client = TestClient(app)
    _, token = app.state.tokens.create("phone")
    return app, client, {"Authorization": f"Bearer {token}"}


def test_side_chat_api_multi_turn_clear_and_archive_delete_cleanup(tmp_path: Path, tmux: FakeTmux) -> None:
    runner = FakeRunner(reply="Backoff spreads out retries to avoid thundering herds.")
    app, client, auth = _make_side_chat_app(tmp_path, tmux, runner)
    session = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="Plan the launch"))
    next(iter(tmux.panes.values())).screen = "Added exponential backoff to the client."

    listed = client.get(f"/v1/sessions/{session.id}", headers=auth)
    assert listed.status_code == 200
    assert listed.json()["capabilities"]["side_chat"] is True

    empty = client.get(f"/v1/sessions/{session.id}/side-chat", headers=auth)
    assert empty.status_code == 200
    assert empty.json() == {"session_id": session.id, "messages": [], "pending": None}

    # Empty whitespace question is rejected.
    bad = client.post(f"/v1/sessions/{session.id}/side-chat", headers=auth, json={"question": "   "})
    assert bad.status_code == 400

    first = client.post(
        f"/v1/sessions/{session.id}/side-chat",
        headers=auth,
        json={"question": "Explain this term", "quote": "exponential backoff"},
    )
    assert first.status_code == 200
    body = first.json()
    assert body["user_message"]["quote"] == "exponential backoff"
    assert body["assistant_message"]["content"] == "Backoff spreads out retries to avoid thundering herds."
    assert len(body["messages"]) == 2
    assert len(runner.calls) == 1
    runtime_name, _, payload, _ = runner.calls[0]
    assert runtime_name == "claude-code"
    assert "<selected_excerpt>\nexponential backoff\n</selected_excerpt>" in payload
    assert "Added exponential backoff to the client." in payload

    # Follow-up includes prior side-chat history.
    runner.reply = "Usually cap it at 30–60 seconds with jitter."
    second = client.post(
        f"/v1/sessions/{session.id}/side-chat",
        headers=auth,
        json={"question": "Should it have a cap?"},
    )
    assert second.status_code == 200
    assert len(second.json()["messages"]) == 4
    assert "<side_chat_history>" in runner.calls[1][2]
    assert "Explain this term" in runner.calls[1][2]

    # Persisted thread matches.
    fetched = client.get(f"/v1/sessions/{session.id}/side-chat", headers=auth)
    assert fetched.status_code == 200
    assert len(fetched.json()["messages"]) == 4

    # Clear removes history.
    cleared = client.delete(f"/v1/sessions/{session.id}/side-chat", headers=auth)
    assert cleared.status_code == 204
    assert client.get(f"/v1/sessions/{session.id}/side-chat", headers=auth).json()["messages"] == []

    # Add one more message, archive, verify archived session keeps side_chat, then delete and verify cleanup.
    client.post(f"/v1/sessions/{session.id}/side-chat", headers=auth, json={"question": "Before archive"})
    app.state.archiver.archive(session.id)
    archived = client.get(f"/v1/sessions/{session.id}", headers=auth)
    assert archived.status_code == 200
    assert archived.json()["archived_at"] is not None
    assert archived.json()["capabilities"]["side_chat"] is True

    deleted = client.delete(f"/v1/sessions/{session.id}", headers=auth)
    assert deleted.status_code == 204
    assert app.state.side_chat.store.list(session.id) == []


def test_side_chat_remote_dispatch_and_outdated_fallback(tmp_path: Path, tmux: FakeTmux) -> None:
    runner = FakeRunner(reply="Local fallback reply")
    app, _, _ = _make_side_chat_app(tmp_path, tmux, runner)
    session = app.state.sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path), name="Remote work"))
    remote_session = app.state.directory.get(session.id).model_copy(update={"node": "build-box"})

    remote_calls: list[tuple[str, str, str | None]] = []

    def remote_ok(sid: str, runtime: str, instructions: str, payload: str, fork_payload: str | None = None) -> str:
        remote_calls.append((sid, runtime, fork_payload))
        return "From build-box"

    svc: SideChatService = app.state.side_chat
    svc._remote_ask = remote_ok
    assert svc._dispatch(remote_session, "Inst", "Payload", "ForkPayload") == "From build-box"
    assert remote_calls == [(session.id, "codex", "ForkPayload")]

    def remote_old(sid: str, runtime: str, instructions: str, payload: str, fork_payload: str | None = None) -> str:
        raise NodeOutdated("build-box")

    svc._remote_ask = remote_old
    assert svc._dispatch(remote_session, "Inst", "Payload", "ForkPayload") == "Local fallback reply"
    assert len(runner.calls) == 1
    assert runner.calls[0][0] == "codex"

    # Offline remote session is refused.
    offline_session = remote_session.model_copy(update={"offline": True})
    orig_get = svc.directory.get
    svc.directory.get = lambda sid: offline_session if sid == session.id else orig_get(sid)  # type: ignore[method-assign]
    with pytest.raises(Conflict, match="offline"):
        svc.ask(session.id, AskSideChat(question="Still there?"))


@pytest.mark.parametrize("runtime_name", ["claude-code", "codex", "antigravity"])
def test_side_chat_supported_across_all_runtimes(
    tmp_path: Path, tmux: FakeTmux, runtime_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    runner = FakeRunner(reply=f"Reply from {runtime_name}")
    app, client, auth = _make_side_chat_app(tmp_path, tmux, runner)
    session = app.state.sessions.create(
        CreateSession(runtime=runtime_name, cwd=str(tmp_path), name=f"{runtime_name} work")
    )
    detail = client.get(f"/v1/sessions/{session.id}", headers=auth)
    assert detail.status_code == 200
    assert detail.json()["capabilities"]["side_chat"] is True

    resp = client.post(
        f"/v1/sessions/{session.id}/side-chat",
        headers=auth,
        json={"question": "Explain", "quote": "idempotency"},
    )
    assert resp.status_code == 200
    assert resp.json()["assistant_message"]["content"] == f"Reply from {runtime_name}"
    assert runner.calls[-1][0] == runtime_name


@pytest.mark.parametrize("runtime_name", ["claude-code", "codex", "antigravity"])
def test_side_chat_exposes_in_flight_pending_and_clears_after_completion_or_error(
    tmp_path: Path, tmux: FakeTmux, runtime_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    started = threading.Event()
    release = threading.Event()

    class BlockingRunner(FakeRunner):
        def ask(
            self,
            runtime: RuntimeConfig,
            instructions: str,
            payload: str,
            *,
            account: AccountBinding | None = None,
            cwd: Path | None = None,
            agent_id: str | None = None,
        ) -> str:
            self.calls.append((runtime.name, instructions, payload, account))
            self.meta.append((cwd, agent_id))
            started.set()
            assert release.wait(timeout=5)
            if self.error is not None:
                raise self.error
            return self.reply

    runner = BlockingRunner(reply=f"Done from {runtime_name}")
    app, client, auth = _make_side_chat_app(tmp_path, tmux, runner)
    session = app.state.sessions.create(
        CreateSession(runtime=runtime_name, cwd=str(tmp_path), name=f"{runtime_name} work")
    )

    result: dict[str, Any] = {}

    def run_ask() -> None:
        result["resp"] = client.post(
            f"/v1/sessions/{session.id}/side-chat",
            headers=auth,
            json={"question": "Explain this", "quote": "selected excerpt"},
        )

    worker = threading.Thread(target=run_ask)
    worker.start()
    assert started.wait(timeout=5)

    during = client.get(f"/v1/sessions/{session.id}/side-chat", headers=auth)
    assert during.status_code == 200
    assert during.json() == {
        "session_id": session.id,
        "messages": [],
        "pending": {"question": "Explain this", "quote": "selected excerpt"},
    }

    # Concurrent ask and clear are rejected while a reply is in flight.
    concurrent = client.post(f"/v1/sessions/{session.id}/side-chat", headers=auth, json={"question": "Another"})
    assert concurrent.status_code == 409
    assert client.delete(f"/v1/sessions/{session.id}/side-chat", headers=auth).status_code == 409

    release.set()
    worker.join(timeout=5)
    assert result["resp"].status_code == 200

    after = client.get(f"/v1/sessions/{session.id}/side-chat", headers=auth)
    assert after.status_code == 200
    assert after.json()["pending"] is None
    assert len(after.json()["messages"]) == 2
    assert after.json()["messages"][1]["content"] == f"Done from {runtime_name}"

    # Failed requests also clear pending and leave persisted history intact.
    started.clear()
    release.clear()
    runner.error = Unavailable("timed out")
    worker2 = threading.Thread(target=run_ask)
    worker2.start()
    assert started.wait(timeout=5)
    assert client.get(f"/v1/sessions/{session.id}/side-chat", headers=auth).json()["pending"] == {
        "question": "Explain this",
        "quote": "selected excerpt",
    }
    release.set()
    worker2.join(timeout=5)
    assert result["resp"].status_code == 503
    after_err = client.get(f"/v1/sessions/{session.id}/side-chat", headers=auth)
    assert after_err.status_code == 200
    assert after_err.json()["pending"] is None
    assert len(after_err.json()["messages"]) == 2


def test_cli_runner_uses_session_cwd_and_fork_args(tmp_path: Path) -> None:
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    script = tmp_path / "fork_agent.py"
    script.write_text(
        "import json, os, pathlib, sys\n"
        "out = pathlib.Path(sys.argv[1])\n"
        "data = {\n"
        "  'argv': sys.argv[2:],\n"
        "  'cwd': os.getcwd(),\n"
        "  'stdin': sys.stdin.read(),\n"
        "  'out_in_project': out.parent == pathlib.Path(os.getcwd()),\n"
        "}\n"
        "out.write_text(json.dumps(data), encoding='utf-8')\n",
        encoding="utf-8",
    )
    runtime = RuntimeConfig(
        name="custom-fork",
        binary=sys.executable,
        side_chat=SideChatConfig(
            args=[str(script), "{output_file}", "plain"],
            fork_args=[str(script), "{output_file}", "fork", "{agent_id}"],
            input="stdin",
            fork_input="stdin_combined",
            output="file",
        ),
    )
    runner = CliSideChatRunner(tmp_path / "runs")
    out = runner.ask(runtime, "Rules", "Question", cwd=project_dir, agent_id="sess-uuid-123")
    assert '"argv": ["fork", "sess-uuid-123"]' in out
    assert f'"cwd": "{project_dir}"' in out
    assert '"stdin": "Rules\\n\\nQuestion"' in out
    assert '"out_in_project": false' in out

    # Non-existent cwd safely falls back to the temporary directory.
    out_plain = runner.ask(runtime, "Rules", "Question", cwd=tmp_path / "missing")
    assert '"argv": ["plain"]' in out_plain
    assert '"stdin": "Question"' in out_plain


@pytest.mark.parametrize("runtime_name", ["claude-code", "codex", "antigravity"])
def test_side_chat_forks_when_configured_and_passes_session_cwd(
    tmp_path: Path, tmux: FakeTmux, runtime_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    project_dir = tmp_path / f"proj-{runtime_name}"
    project_dir.mkdir()
    agent_uuid = "11111111-2222-3333-4444-555555555555"

    class ForkAwareRunner(FakeRunner):
        def __init__(self, fail_fork: Exception | None = None) -> None:
            super().__init__(reply="Fallback reply")
            self.fail_fork = fail_fork

        def ask(
            self,
            runtime: RuntimeConfig,
            instructions: str,
            payload: str,
            *,
            account: AccountBinding | None = None,
            cwd: Path | None = None,
            agent_id: str | None = None,
        ) -> str:
            self.calls.append((runtime.name, instructions, payload, account))
            self.meta.append((cwd, agent_id))
            if agent_id is not None:
                if self.fail_fork is not None:
                    raise self.fail_fork
                return f"Forked reply from {agent_id}"
            return self.reply

    runner = ForkAwareRunner()
    app, client, auth = _make_side_chat_app(tmp_path, tmux, runner)
    session = app.state.sessions.create(
        CreateSession(runtime=runtime_name, cwd=str(project_dir), name=f"{runtime_name} work")
    )
    next(iter(tmux.panes.values())).screen = "Main session screen context."
    rec = app.state.sessions.repo.get(session.id)
    assert rec is not None
    app.state.sessions.repo.upsert(replace(rec, agent_id=agent_uuid))

    has_fork = app.state.sessions.runtimes[runtime_name].config.side_chat.fork_args is not None
    resp = client.post(
        f"/v1/sessions/{session.id}/side-chat",
        headers=auth,
        json={"question": "Why did we do that?"},
    )
    assert resp.status_code == 200
    if has_fork:
        assert resp.json()["assistant_message"]["content"] == f"Forked reply from {agent_uuid}"
        assert runner.meta[-1] == (project_dir, agent_uuid)
        assert "<session_context>" not in runner.calls[-1][2]

        # When fork exits non-zero (SideChatCommandFailed), service falls back to full context prompt.
        runner.fail_fork = SideChatCommandFailed("session not flushed yet")
        fallback = client.post(
            f"/v1/sessions/{session.id}/side-chat",
            headers=auth,
            json={"question": "Fallback check"},
        )
        assert fallback.status_code == 200
        assert fallback.json()["assistant_message"]["content"] == "Fallback reply"
        assert runner.meta[-2] == (project_dir, agent_uuid)
        assert runner.meta[-1] == (project_dir, None)
        assert "<session_context>" in runner.calls[-1][2]
        assert "Main session screen context." in runner.calls[-1][2]

        # Plain Unavailable (timeout or missing binary) propagates immediately without a second attempt.
        runner.fail_fork = Unavailable("side chat timed out waiting for the agent")
        before_count = len(runner.calls)
        timed_out = client.post(
            f"/v1/sessions/{session.id}/side-chat",
            headers=auth,
            json={"question": "Timeout check"},
        )
        assert timed_out.status_code == 503
        assert len(runner.calls) == before_count + 1
    else:
        assert resp.json()["assistant_message"]["content"] == "Fallback reply"
        assert runner.meta[-1] == (project_dir, None)
        assert "<session_context>" in runner.calls[-1][2]
