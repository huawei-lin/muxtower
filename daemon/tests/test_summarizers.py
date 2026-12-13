"""Summarizers by runtime: a runtime TOML's `summarizer` names an adapter (`summaries/cli.py` SUMMARIZERS);
`summaries.provider` names a runtime that has one, else summaries are off, logged; the app's choices are
those runtimes."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.builders import build_summaries, summarizing_runtimes
from muxtower.config import load_settings
from muxtower.errors import Invalid
from muxtower.infra.db import Database
from muxtower.runtimes.spec import load_runtimes
from muxtower.summaries.cli import ClaudeCodeSummarizer, CodexSummarizer


def _summarizer(tmp_path: Path, runtimes_dir: Path | None = None, **summaries: object) -> object:
    settings = load_settings(
        config_file=tmp_path / "none.toml", env={}, overrides={"state_dir": tmp_path / "state", "summaries": summaries}
    )
    db = Database(settings.db_path)
    db.migrate()
    return build_summaries(settings, db, load_runtimes(runtimes_dir)).summarizer


def test_the_shipped_runtimes_say_how_they_summarize() -> None:
    runtimes = load_runtimes(None)
    assert runtimes["claude-code"].config.summarizer == "claude-print"
    assert runtimes["codex"].config.summarizer == "codex-exec"
    assert runtimes["opencode"].config.summarizer is None
    assert summarizing_runtimes(runtimes) == {"claude-code": "Claude Code", "codex": "Codex"}


def test_the_old_provider_names_are_runtime_names_and_still_resolve(tmp_path: Path) -> None:
    claude = _summarizer(tmp_path, provider="claude-code")
    assert isinstance(claude, ClaudeCodeSummarizer) and claude.binary == "claude" and claude.model == "haiku"
    codex = _summarizer(tmp_path, provider="codex", model="o3", binary="/opt/codex")
    assert isinstance(codex, CodexSummarizer) and codex.binary == "/opt/codex" and codex.model == "o3"
    assert _summarizer(tmp_path) is None  # off


def test_a_provider_that_names_no_runtime_with_a_summarizer_is_off_and_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert _summarizer(tmp_path, provider="opencode") is None
    assert _summarizer(tmp_path, provider="aider") is None
    assert "summaries off: provider 'aider' is no runtime that summarizes" in caplog.text


def test_a_runtime_file_naming_an_unknown_adapter_loses_only_that(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "codex.toml").write_text('name = "codex"\nbinary = "codex"\nsummarizer = "codex-telepathy"\n')
    runtimes = load_runtimes(tmp_path)
    assert runtimes["codex"].config.summarizer is None and runtimes["codex"].config.binary == "codex"
    assert "ignoring summarizer in runtime file codex.toml" in caplog.text
    # A file that leaves it out keeps the shipped one (it is the shipped TOML's, like the label).
    (tmp_path / "codex.toml").write_text('name = "codex"\nbinary = "codex"\n')
    assert load_runtimes(tmp_path)["codex"].config.summarizer == "codex-exec"


def test_the_settings_choices_are_the_runtimes_that_summarize(make_app: Callable[..., FastAPI]) -> None:
    service = make_app().state.feature_settings
    view = next(v for v in service.views() if v.key == "summaries.provider")
    assert view.choices == ["off", "claude-code", "codex"] and view.choice_labels == ["Off", "Claude Code", "Codex"]
    service.change({"summaries.provider": "codex"}, "phone")
    with pytest.raises(Invalid, match="no 'opencode' here"):
        service.change({"summaries.provider": "opencode"}, "phone")
