"""Process plugins from each runtime's declared `processes`, and "headless" as its source says it
(`Capabilities.headless`). Sources with their own loop given as a list (`create_app(sources=…)`) are
covered where the Codex sources are."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.agents.codex.processes import CodexProcesses, is_codex_client
from muxtower.agents.plugins import process_plugins
from muxtower.mcp.describe import harness
from muxtower.runtimes.spec import builtin_spec, load_runtimes
from muxtower.sessions.claude_processes import ClaudeProcesses
from muxtower.sessions.decorate import decorate
from muxtower.sessions.models import Session
from muxtower.sessions.ports import SessionSource
from muxtower.sources.codex.thread import CodexThread, to_session
from tests.test_notify_text import session


def test_each_runtime_declaring_processes_gets_its_plugin_with_its_home_and_binary(tmp_path: Path) -> None:
    acme = builtin_spec("codex").model_copy(
        update={"name": "acme", "binary": "/opt/acme/bin/acme", "account_home_env": "ACME_HOME",
                "account_default_folder": ".acme"}
    )  # fmt: skip
    specs = {"claude-code": builtin_spec("claude-code"), "acme": acme, "opencode": builtin_spec("opencode")}
    plugins = process_plugins(specs, lambda runtime: runtime == "acme")
    assert [type(p) for p in plugins] == [ClaudeProcesses, CodexProcesses]  # opencode declares none
    codex = plugins[1]
    assert isinstance(codex, CodexProcesses)
    assert codex.binary == "/opt/acme/bin/acme" and codex.shared and codex.home.name == ".acme"


def test_a_client_is_known_by_the_runtimes_binary_not_its_name() -> None:
    assert is_codex_client(["/usr/bin/acme", "resume"], "/opt/acme/bin/acme")
    assert not is_codex_client(["/usr/bin/codex"], "/opt/acme/bin/acme")
    assert not is_codex_client(["acme", "app-server"], "acme")  # its server, not a client


def test_an_unknown_plugin_in_a_runtime_file_is_dropped_with_a_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "codex.toml").write_text('name = "codex"\nbinary = "codex"\nprocesses = "telepathy"\n')
    assert load_runtimes(tmp_path)["codex"].config.processes is None
    assert "ignoring processes in runtime file codex.toml" in caplog.text
    (tmp_path / "codex.toml").write_text('name = "codex"\nbinary = "codex"\n')  # left out: the shipped one
    assert load_runtimes(tmp_path)["codex"].config.processes == "codex"


def test_headless_is_what_the_source_says() -> None:
    thread = CodexThread({"id": "019a-thread", "cwd": "/home/me/projects/web", "name": "Plan the launch"})
    assert to_session(thread).capabilities.headless
    assert not to_session(thread, shared=True).capabilities.headless
    assert harness(to_session(thread).model_copy(update={"runtime_label": "Codex"})) == "Codex (headless)"


def test_an_older_nodes_headless_thread_still_says_so(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    old = session(id="mac~t1", node="mac", machine="mac", source=SessionSource.CODEX, runtime="codex")
    sent = old.model_dump(mode="json")
    del sent["capabilities"]["headless"]  # as a node from before the field sends it
    decorated = decorate(Session.model_validate(sent), app.state.directory)
    assert decorated.capabilities.headless
    shared = Session.model_validate({**sent, "source": SessionSource.CODEX_SHARED})
    assert not decorate(shared, app.state.directory).capabilities.headless
