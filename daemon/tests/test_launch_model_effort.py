"""Tests for per-session model & effort selection, discovery, persistence, MCP, and Hub<->Node sync."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.config import Settings
from muxtower.errors import Invalid
from muxtower.infra.db import Database
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.session_tools import StartArgs
from muxtower.nodes.api import NodeApi
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello
from muxtower.runtimes.model_discovery import (
    ModelCatalog,
    parse_app_server_models,
    parse_cli_lines,
    parse_cli_table,
    parse_model_catalog_json,
    parse_models_cache_json,
    read_cli_defaults,
)
from muxtower.runtimes.models import ModelInfo, RuntimeInfo
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.interrupted import launch_options
from muxtower.sessions.launch import launch_args
from muxtower.sessions.launch_prefs import LaunchPrefsStore
from muxtower.sessions.launcher import model_of_label
from muxtower.sessions.models import CreateSession
from muxtower.sources.codex.ports import Message
from muxtower.sources.codex.service import CodexSource
from muxtower.sources.codex.store import FileThreadStore
from tests.fakes import FakeTmux

RUNTIMES = load_runtimes(None)


def _client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tmux: FakeTmux | None = None
) -> tuple[TestClient, str, FakeTmux]:
    monkeypatch.setenv("HOME", str(tmp_path))
    fake = tmux or FakeTmux()
    settings = Settings(state_dir=tmp_path / "state", config_dir=tmp_path / "config")
    app = create_app(settings, tmux=fake, run_loops=False)
    token = app.state.tokens.create("owner-browser")[1]
    return TestClient(app), token, fake


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _command_argv(tmux: FakeTmux) -> list[str]:
    """Returns the last launched pane's agent argv."""
    assert tmux.panes, "no tmux pane was launched"
    last = list(tmux.panes.values())[-1]
    return list(last.argv)


def test_antigravity_default_is_the_model_its_settings_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its settings.json holds the model's label, not the id `--model` takes."""
    monkeypatch.setenv("HOME", str(tmp_path))
    config = RUNTIMES["antigravity"].config
    assert read_cli_defaults(config) == (None, None)
    folder = tmp_path / ".gemini" / "antigravity-cli"
    folder.mkdir(parents=True)
    (folder / "settings.json").write_text('{"model": "Claude Opus 5.5 (Medium)"}', encoding="utf-8")
    assert read_cli_defaults(config) == ("Claude Opus 5.5 (Medium)", None)
    models = [
        ModelInfo(id="gemini-4-neon-high", label="Gemini Neon (High)"),
        ModelInfo(id="claude-opus-5-5-medium", label="Claude Opus 5.5 (Medium)"),
    ]
    efforts = {"low", "medium", "high"}
    assert model_of_label("Claude Opus 5.5 (Medium)", models, efforts) == ("claude-opus-5-5-medium", "medium")
    assert model_of_label("claude-opus-5-5-medium", models, efforts) == ("claude-opus-5-5-medium", None)
    assert model_of_label("A model no list has", models, efforts) == (None, None)
    assert model_of_label("Anything", [], efforts) == (None, None)


class TestLaunchArgsAllRuntimes:
    @pytest.mark.parametrize(
        ("runtime_name", "model", "effort", "expected_subseq"),
        [
            ("claude-code", "opus", "high", ["--model", "opus", "--effort", "high"]),
            ("codex", "gpt-5.4", "xhigh", ["--model", "gpt-5.4", "-c", "model_reasoning_effort=xhigh"]),
            ("antigravity", "gemini-4-neon-high", "medium", ["--model", "gemini-4-neon-high", "--effort", "medium"]),
            (
                "opencode",
                "anthropic/claude-sonnet-4-5",
                "max",
                ["--model", "anthropic/claude-sonnet-4-5", "--variant", "max"],
            ),
        ],
    )
    def test_emits_runtime_specific_flags_and_preserves_for_recovery(
        self, runtime_name: str, model: str, effort: str, expected_subseq: list[str]
    ) -> None:
        config = RUNTIMES[runtime_name].config
        built = launch_args(config, "agent", [], [], model=model, effort=effort)
        assert built == expected_subseq
        # Recovery (`launch_options`) must keep every model & effort flag/value pair.
        assert launch_options(built, config) == expected_subseq

    @pytest.mark.parametrize("runtime_name", ["claude-code", "codex", "antigravity", "opencode"])
    def test_agent_default_adds_no_flags(self, runtime_name: str) -> None:
        config = RUNTIMES[runtime_name].config
        assert launch_args(config, "agent", [], [], model="", effort="") == []
        assert launch_args(config, "agent", [], [], model="agent", effort="agent") == []
        assert launch_args(config, "agent", [], [], model=None, effort=None) == []

    def test_extra_args_win_without_duplicating_flags(self) -> None:
        claude = RUNTIMES["claude-code"].config
        built = launch_args(
            claude,
            "agent",
            ["--model", "haiku", "--effort", "low"],
            ["--model=sonnet", "--effort", "max"],
            model="opus",
            effort="high",
        )
        assert built == ["--model", "haiku", "--effort", "low", "--model=sonnet", "--effort", "max"]

        codex = RUNTIMES["codex"].config
        built_codex = launch_args(
            codex,
            "agent",
            ["-m", "o3", "-c", "model_reasoning_effort=low"],
            ["-m", "gpt-5.4", "-c", "model_reasoning_effort=medium"],
            model="gpt-5.3-codex",
            effort="xhigh",
        )
        assert built_codex == [
            "-m",
            "o3",
            "-c",
            "model_reasoning_effort=low",
            "-m",
            "gpt-5.4",
            "-c",
            "model_reasoning_effort=medium",
        ]

    def test_explicit_choice_replaces_daemon_default_args(self) -> None:
        claude = RUNTIMES["claude-code"].config
        built = launch_args(
            claude,
            "agent",
            ["--model", "sonnet", "--effort=low", "--verbose"],
            [],
            model="opus",
            effort="high",
        )
        assert built == ["--verbose", "--model", "opus", "--effort", "high"]

        codex = RUNTIMES["codex"].config
        built_codex = launch_args(
            codex,
            "agent",
            ["-m", "o3", "-c", "model_reasoning_effort=low", "-c", "sandbox=off"],
            [],
            model="gpt-5.4",
            effort="xhigh",
        )
        assert built_codex == ["-c", "sandbox=off", "--model", "gpt-5.4", "-c", "model_reasoning_effort=xhigh"]

    def test_rejects_invalid_model_and_effort(self) -> None:
        claude = RUNTIMES["claude-code"].config
        for bad in ("--dangerously-skip-permissions", "-m", "opus high", "opus\nhi", "opus\x1b[31m"):
            with pytest.raises(Invalid):
                launch_args(claude, "agent", [], [], model=bad)
        with pytest.raises(Invalid, match="effort level"):
            launch_args(claude, "agent", [], [], effort="turbo")


class TestModelDiscovery:
    def test_parse_cli_table_strips_ansi_and_spinners(self) -> None:
        raw = (
            "\r⠋ Fetching available models...\r⠙ Fetching available models...\r"
            "gemini-4-neon-high            Gemini Neon (High)\n"
            "\x1b[32mgemini-4-neon-xhigh\x1b[0m           Gemini Neon (XHigh)\n"
            "claude-opus-5-5-high          Claude Opus 5.5 (High)\n"
            "gemini-4-neon-high            Duplicate Ignored\n"
            "Not a valid line with leading spaces --flag\n"
        )
        assert parse_cli_table(raw) == [
            ModelInfo(id="gemini-4-neon-high", label="Gemini Neon (High)"),
            ModelInfo(id="gemini-4-neon-xhigh", label="Gemini Neon (XHigh)"),
            ModelInfo(id="claude-opus-5-5-high", label="Claude Opus 5.5 (High)"),
        ]

    def test_parse_cli_lines(self) -> None:
        raw = "\x1b[0manthropic/claude-sonnet-4-5\nopenai/gpt-5.4\nanthropic/claude-sonnet-4-5\n--ignore\n"
        assert parse_cli_lines(raw) == [
            ModelInfo(id="anthropic/claude-sonnet-4-5", label="anthropic/claude-sonnet-4-5"),
            ModelInfo(id="openai/gpt-5.4", label="openai/gpt-5.4"),
        ]

    def test_parse_models_cache_json_and_isolated_home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        codex_home = tmp_path / "custom-codex-home"
        codex_home.mkdir()
        monkeypatch.setenv("CODEX_HOME", str(codex_home))
        (codex_home / "models_cache.json").write_text(
            json.dumps(
                {
                    "models": [
                        {"slug": "gpt-5.4", "display_name": "GPT-5.4 Latest", "visibility": "list"},
                        {"slug": "gpt-hidden", "display_name": "Hidden", "visibility": "hide"},
                        {"slug": "gpt-unsupported", "display_name": "No API", "supported_in_api": False},
                        {"id": "gpt-5.5-preview", "name": "GPT-5.5 Preview"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        parsed = parse_models_cache_json((codex_home / "models_cache.json").read_text(encoding="utf-8"))
        assert parsed == [
            ModelInfo(id="gpt-5.4", label="GPT-5.4 Latest"),
            ModelInfo(id="gpt-5.5-preview", label="GPT-5.5 Preview"),
        ]

        monkeypatch.setattr("muxtower.runtimes.model_discovery.shutil.which", lambda _: None)
        changed = threading.Event()
        catalog = ModelCatalog(home=tmp_path, on_change=changed.set, enabled=True)
        # First call returns fast local seed immediately (non-blocking) and schedules background refresh.
        initial = catalog.models_for(RUNTIMES["codex"].config)
        assert initial == [
            ModelInfo(id="gpt-5.4", label="GPT-5.4 Latest"),
            ModelInfo(id="gpt-5.5-preview", label="GPT-5.5 Preview"),
        ]
        assert changed.wait(timeout=3.0), "background discovery did not fire on_change"
        refreshed = catalog.models_for(RUNTIMES["codex"].config)
        assert refreshed[0] == ModelInfo(id="gpt-5.4", label="GPT-5.4 Latest")
        assert any(m.id == "gpt-5.5-preview" for m in refreshed)

    def test_parse_app_server_models_orders_default_first_and_skips_hidden(self) -> None:
        payload = {
            "data": [
                {"id": "gpt-6.2-astra", "displayName": "GPT-6.2-Astra", "hidden": False, "isDefault": False},
                {"id": "gpt-hidden", "displayName": "Hidden", "hidden": True, "isDefault": False},
                {"id": "gpt-6.3-astra", "displayName": "GPT-6.3-Astra", "hidden": False, "isDefault": True},
            ]
        }
        assert parse_app_server_models(payload) == [
            ModelInfo(id="gpt-6.3-astra", label="GPT-6.3-Astra"),
            ModelInfo(id="gpt-6.2-astra", label="GPT-6.2-Astra"),
        ]

    def test_parse_model_catalog_dir_skips_badges_and_deprecated(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        claude_dir = tmp_path / "claude-home"
        cat_dir = claude_dir / "cache" / "model-catalog"
        cat_dir.mkdir(parents=True)
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_dir))
        (cat_dir / "abc-cc.badges.json").write_text(
            '{"catalog":{"config":{"models":[{"id":"bad"}]}}}', encoding="utf-8"
        )
        catalog_json = json.dumps(
            {
                "catalog": {
                    "config": {
                        "models": [
                            {"id": "claude-opus-5-5", "name": "Opus 5.5", "section": "main"},
                            {"id": "claude-sonnet-5-5", "name": "Sonnet 5.5", "section": "main"},
                            {"id": "claude-old", "name": "Old", "section": "deprecated", "disabled": True},
                        ]
                    }
                }
            }
        )
        (cat_dir / "abc-cc.json").write_text(catalog_json, encoding="utf-8")
        assert parse_model_catalog_json(catalog_json) == [
            ModelInfo(id="claude-opus-5-5", label="Opus 5.5"),
            ModelInfo(id="claude-sonnet-5-5", label="Sonnet 5.5"),
        ]
        catalog = ModelCatalog(home=tmp_path, enabled=True)
        models, discovered = catalog.lookup(RUNTIMES["claude-code"].config)
        assert discovered is True
        assert models == [
            ModelInfo(id="claude-opus-5-5", label="Opus 5.5"),
            ModelInfo(id="claude-sonnet-5-5", label="Sonnet 5.5"),
        ]


class TestLaunchPrefsPersistenceAndApi:
    def test_store_roundtrip_and_partial_updates(self, tmp_path: Path) -> None:
        db = Database(tmp_path / "state.db")
        db.migrate()
        store = LaunchPrefsStore(db)
        assert store.get("claude-code").model == ""
        store.save("claude-code", model="opus", effort="high")
        assert store.get("claude-code").model == "opus"
        assert store.get("claude-code").effort == "high"
        # Updating only effort preserves model.
        store.save("claude-code", effort="medium")
        assert store.get("claude-code").model == "opus"
        assert store.get("claude-code").effort == "medium"
        # Resetting back to agent default clears cleanly.
        store.save("claude-code", model="", effort="")
        assert store.get("claude-code").model == ""
        assert store.get("claude-code").effort == ""

    def test_owner_create_remembers_per_runtime_and_cli_does_not_overwrite(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        work = tmp_path / "work"
        work.mkdir()
        client, token, fake = _client(tmp_path, monkeypatch)

        # Start Claude Code with opus + high
        res = client.post(
            "/v1/sessions",
            json={"runtime": "claude-code", "cwd": str(work), "model": "opus", "effort": "high"},
            headers=_auth(token),
        )
        assert res.status_code == 201, res.text
        argv = _command_argv(fake)
        assert "--model" in argv and argv[argv.index("--model") + 1] == "opus"
        assert "--effort" in argv and argv[argv.index("--effort") + 1] == "high"

        # Start Codex with gpt-5.4 + xhigh
        res2 = client.post(
            "/v1/sessions",
            json={"runtime": "codex", "cwd": str(work), "model": "gpt-5.4", "effort": "xhigh"},
            headers=_auth(token),
        )
        assert res2.status_code == 201, res2.text
        argv2 = _command_argv(fake)
        assert "--model" in argv2 and argv2[argv2.index("--model") + 1] == "gpt-5.4"
        assert "model_reasoning_effort=xhigh" in argv2

        # GET /v1/runtimes reflects each runtime's own remembered defaults (and concrete fallbacks for others)
        by_name = {r["name"]: r for r in client.get("/v1/runtimes", headers=_auth(token)).json()}
        assert by_name["claude-code"]["default_model"] == "opus"
        assert by_name["claude-code"]["default_effort"] == "high"
        assert by_name["claude-code"]["supports_model"] is True
        assert by_name["codex"]["default_model"] == "gpt-5.4"
        assert by_name["codex"]["default_effort"] == "xhigh"
        assert by_name["antigravity"]["default_effort"] == "high"

        # CLI token (`muxtower run`) must NOT overwrite the owner's remembered defaults
        cli_token = (tmp_path / "state" / "cli-token").read_text(encoding="utf-8").strip()
        res_cli = client.post(
            "/v1/sessions",
            json={"runtime": "claude-code", "cwd": str(work), "model": "haiku", "effort": "low"},
            headers=_auth(cli_token),
        )
        assert res_cli.status_code == 201
        by_name_after_cli = {r["name"]: r for r in client.get("/v1/runtimes", headers=_auth(token)).json()}
        assert by_name_after_cli["claude-code"]["default_model"] == "opus"
        assert by_name_after_cli["claude-code"]["default_effort"] == "high"

        # Owner explicitly clearing saved preference falls back to concrete runtime default (never None)
        res_reset = client.post(
            "/v1/sessions",
            json={"runtime": "claude-code", "cwd": str(work), "model": "", "effort": ""},
            headers=_auth(token),
        )
        assert res_reset.status_code == 201
        by_name_after_reset = {r["name"]: r for r in client.get("/v1/runtimes", headers=_auth(token)).json()}
        assert by_name_after_reset["claude-code"]["default_model"] == "sonnet"
        assert by_name_after_reset["claude-code"]["default_effort"] == "high"

    def test_reads_concrete_defaults_from_cli_config_files_before_first_launch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        codex_dir = tmp_path / "codex-home"
        codex_dir.mkdir()
        monkeypatch.setenv("CODEX_HOME", str(codex_dir))
        (codex_dir / "config.toml").write_text(
            'model = "gpt-6.1-sol"\nmodel_reasoning_effort = "xhigh"\n', encoding="utf-8"
        )
        claude_dir = tmp_path / "claude-home"
        claude_dir.mkdir()
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_dir))
        (claude_dir / "settings.json").write_text(
            json.dumps({"model": "opus", "effortLevel": "medium"}), encoding="utf-8"
        )

        assert read_cli_defaults(RUNTIMES["codex"].config, home=tmp_path) == ("gpt-6.1-sol", "xhigh")
        assert read_cli_defaults(RUNTIMES["claude-code"].config, home=tmp_path) == ("opus", "medium")

        client, token, _ = _client(tmp_path, monkeypatch)
        by_name = {r["name"]: r for r in client.get("/v1/runtimes", headers=_auth(token)).json()}
        assert by_name["codex"]["default_model"] == "gpt-6.1-sol"
        assert by_name["codex"]["default_effort"] == "xhigh"
        assert by_name["claude-code"]["default_model"] == "opus"
        assert by_name["claude-code"]["default_effort"] == "medium"

    def test_mcp_start_session_passes_model_and_effort_without_clobbering_owner_prefs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        work = tmp_path / "work"
        work.mkdir()
        client, token, fake = _client(tmp_path, monkeypatch)

        # Owner picks opus + high first
        assert (
            client.post(
                "/v1/sessions",
                json={"runtime": "claude-code", "cwd": str(work), "model": "opus", "effort": "high"},
                headers=_auth(token),
            ).status_code
            == 201
        )

        # Agent spawns a cheap subagent via MCP start_session
        reset = CALLER.set(Caller(actor="session:parent", session_id="parent"))
        try:
            text = client.app.state.mcp.session_tools.start_session(
                StartArgs(cwd=str(work), runtime="claude-code", model="haiku", effort="low")
            )
        finally:
            CALLER.reset(reset)
        assert "Started" in text
        argv = _command_argv(fake)
        assert "--model" in argv and argv[argv.index("--model") + 1] == "haiku"
        assert "--effort" in argv and argv[argv.index("--effort") + 1] == "low"

        # Owner's remembered default is still opus + high!
        by_name = {r["name"]: r for r in client.get("/v1/runtimes", headers=_auth(token)).json()}
        assert by_name["claude-code"]["default_model"] == "opus"
        assert by_name["claude-code"]["default_effort"] == "high"

    def test_headless_codex_passes_model_and_effort_and_remembers(self, tmp_path: Path) -> None:
        calls: list[tuple[str, dict[str, Any]]] = []

        class FakeCodexPort:
            def ensure(self) -> bool:
                return True

            def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
                calls.append((method, params))
                if method == "thread/start":
                    return {"thread": {"id": "thr-1", "cwd": params["cwd"], "status": {"type": "idle"}}}
                return {}

            def respond(self, request_id: int | str, result: Any) -> None:
                pass

            def next_message(self, timeout: float) -> Message | None:
                return None

            def close(self) -> None:
                pass

        source = CodexSource(FakeCodexPort(), FileThreadStore(tmp_path / "threads.json"))
        started = source.start(str(tmp_path), "headless-test", model="gpt-5.4", effort="high")
        assert started.id == "thr-1"
        assert calls[0] == (
            "thread/start",
            {
                "cwd": str(tmp_path),
                "approvalPolicy": "on-request",
                "sandbox": "workspace-write",
                "model": "gpt-5.4",
                "reasoningEffort": "high",
            },
        )


class TestHubNodeLaunchPrefs:
    def test_node_create_forwards_model_effort_and_updates_node_runtimes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import asyncio

        monkeypatch.setenv("HOME", str(tmp_path))
        hub_settings = Settings(state_dir=tmp_path / "hub-state", config_dir=tmp_path / "hub-config")
        hub_app = create_app(hub_settings, tmux=FakeTmux(), run_loops=False)
        node_tmux = FakeTmux()
        node_settings = Settings(state_dir=tmp_path / "node-state", config_dir=tmp_path / "node-config")
        node_app = create_app(node_settings, tmux=node_tmux, run_loops=False)
        node_work = tmp_path / "node-work"
        node_work.mkdir()

        node_api = NodeApi(
            node_app.state.directory,
            node_app.state.launcher,
            node_app.state.archiver,
            node_app.state.placements,
            node_app.state.audit,
            node_app.state.monitor.processes,
        )
        hub = hub_app.state.nodes
        name, _ = hub.claim("gpu-box")
        seen_create: list[dict[str, Any]] = []

        async def run() -> None:
            async def send(frame: str) -> None:
                req = json.loads(frame)
                if req["method"] == "create":
                    seen_create.append(req["params"])
                result = await asyncio.to_thread(node_api.handle, req["method"], req["params"])
                link.answered({"id": req["id"], "result": result})

            async def hangup(_: int) -> None:
                pass

            link = NodeLink(name, send, hangup)
            hello = Hello(
                protocol=PROTOCOL,
                oldest=1,
                name=name,
                version="0.1.361",
                runtimes=node_app.state.launcher.runtimes(),
                launch_prefs=True,
            )
            hub.take(name, link, hello)

            created = await asyncio.to_thread(
                hub_app.state.launcher.create,
                CreateSession(runtime="claude-code", node=name, cwd=str(node_work), model="opus", effort="xhigh"),
                remember_prefs=True,
            )
            assert created.node == name

        asyncio.run(run())
        assert seen_create and seen_create[0]["remember_prefs"] is True
        assert seen_create[0]["request"]["model"] == "opus"
        assert seen_create[0]["request"]["effort"] == "xhigh"
        argv = _command_argv(node_tmux)
        assert "--model" in argv and argv[argv.index("--model") + 1] == "opus"
        assert "--effort" in argv and argv[argv.index("--effort") + 1] == "xhigh"

        # Node persisted launch_prefs in its own DB
        node_pref = node_app.state.sessions.launch_prefs.get("claude-code")
        assert node_pref.model == "opus"
        assert node_pref.effort == "xhigh"

        # Hub immediately advertises updated default_model / default_effort for gpu-box
        gpu = next(n for n in hub.infos() if n.name == name)
        claude_rt = next(r for r in gpu.runtimes if r.name == "claude-code")
        assert claude_rt.default_model == "opus"
        assert claude_rt.default_effort == "xhigh"

        # A `runtimes` event from the node updates discovered models on the hub
        updated_runtimes = node_app.state.launcher.runtimes()
        for rt in updated_runtimes:
            if rt.name == "antigravity":
                rt.models = [ModelInfo(id="gemini-4-neon-high", label="Gemini Neon (High)")]
        hub.on_event(name, "runtimes", [r.model_dump(mode="json") for r in updated_runtimes])
        gpu_after = next(n for n in hub.infos() if n.name == name)
        agy_rt = next(r for r in gpu_after.runtimes if r.name == "antigravity")
        assert agy_rt.models == [ModelInfo(id="gemini-4-neon-high", label="Gemini Neon (High)")]

    def test_older_node_without_launch_prefs_capability_receives_no_unknown_fields(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import asyncio

        monkeypatch.setenv("HOME", str(tmp_path))
        hub_settings = Settings(state_dir=tmp_path / "hub-state", config_dir=tmp_path / "hub-config")
        hub_app = create_app(hub_settings, tmux=FakeTmux(), run_loops=False)
        node_settings = Settings(state_dir=tmp_path / "node-state", config_dir=tmp_path / "node-config")
        node_app = create_app(node_settings, tmux=FakeTmux(), run_loops=False)
        node_work = tmp_path / "node-work"
        node_work.mkdir()

        hub = hub_app.state.nodes
        name, _ = hub.claim("old-box")
        seen_params: list[dict[str, Any]] = []

        async def run() -> None:
            async def send(frame: str) -> None:
                req = json.loads(frame)
                seen_params.append(req["params"])
                parsed = CreateSession.model_validate(req["params"]["request"])
                created = await asyncio.to_thread(node_app.state.launcher.create, parsed)
                link.answered({"id": req["id"], "result": created.model_dump(mode="json")})

            async def hangup(_: int) -> None:
                pass

            link = NodeLink(name, send, hangup)
            legacy_hello = Hello(
                protocol=PROTOCOL,
                oldest=1,
                name=name,
                version="0.1.350",
                runtimes=[
                    RuntimeInfo(
                        name="claude-code", label="Claude Code", binary="claude", available=True, has_hooks=True
                    )
                ],
                launch_prefs=False,
            )
            hub.take(name, link, legacy_hello)
            await asyncio.to_thread(
                hub_app.state.launcher.create,
                CreateSession(runtime="claude-code", node=name, cwd=str(node_work), model="opus", effort="high"),
                remember_prefs=True,
            )

        asyncio.run(run())
        assert "remember_prefs" not in seen_params[0]
        assert "model" not in seen_params[0]["request"]
        assert "effort" not in seen_params[0]["request"]
