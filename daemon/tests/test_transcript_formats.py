"""Transcript formats (`sessions/transcript_formats.py`): a runtime names its format, read by the format's key;
only a transcript whose runtime names none is told by its file's name. A name's provenance is neutral, and
what the app shows for it is said by the runtime's label (`sessions/names.py`)."""

from pathlib import Path

import pytest

from muxtower.infra.db import Database
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.names import AGENT, MUXTOWER, SessionNames, source_label
from muxtower.sessions.transcript_formats import SNIFFED_KEPT, TRANSCRIPT_FORMATS, _sniffed, agent_id_of, kind_of


def _names(tmp_path: Path) -> SessionNames:
    db = Database(tmp_path / "n.db")
    db.migrate()
    return SessionNames(db)


ID = "0f8fad5b-d9cb-469f-a165-70867728950e"


def test_each_shipped_runtime_names_a_format_of_the_registry() -> None:
    runtimes = load_runtimes(None)
    assert runtimes["claude-code"].config.transcript == "claude-jsonl"
    assert runtimes["codex"].config.transcript == "codex-rollout"
    assert all(r.config.transcript in {None, *TRANSCRIPT_FORMATS} for r in runtimes.values())


def test_an_unknown_format_in_a_runtime_file_is_dropped_with_a_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "codex.toml").write_text('name = "codex"\nbinary = "codex"\ntranscript = "papyrus"\n')
    assert load_runtimes(tmp_path)["codex"].config.transcript is None
    assert "ignoring transcript in runtime file codex.toml" in caplog.text
    assert "names processes but no transcript" in caplog.text


def test_a_runtime_naming_its_processes_and_its_transcript_is_not_warned(caplog: pytest.LogCaptureFixture) -> None:
    load_runtimes(None)
    assert "names processes but no transcript" not in caplog.text


def test_the_format_comes_from_its_key_and_only_without_one_from_the_files_name(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO", "muxtower.transcripts")
    rollout = f"/srv/rollout-2026-10-26T15-34-31-{ID}.jsonl"
    assert kind_of("claude-jsonl", rollout).key == "claude-jsonl"  # the runtime says, whatever the name
    assert "by its name" not in caplog.text
    assert kind_of(None, rollout).key == "codex-rollout"  # an old record: by its name, logged
    assert kind_of("gone-format", f"/srv/{ID}.jsonl").key == "claude-jsonl"
    assert caplog.text.count("by its name") == 2
    kind_of(None, rollout)
    assert caplog.text.count("by its name") == 2  # once a file
    for n in range(SNIFFED_KEPT + 5):  # the files remembered are bounded
        kind_of(None, f"/srv/{n}.jsonl")
    assert len(_sniffed) <= SNIFFED_KEPT


def test_the_agents_id_is_read_by_the_transcripts_format() -> None:
    assert agent_id_of(f"/p/{ID}.jsonl", "claude-jsonl") == ID
    assert agent_id_of(f"/s/rollout-2026-10-26T15-34-31-{ID}.jsonl", "codex-rollout") == ID
    assert agent_id_of("/p/not-an-id.jsonl", "claude-jsonl") is None
    assert agent_id_of(None, "claude-jsonl") is None


def test_a_format_that_keeps_no_names_gives_none(tmp_path: Path) -> None:
    rollout = tmp_path / "thread.jsonl"
    rollout.write_text('{"type":"ai-title","aiTitle":"Not a rollout line"}\n')
    names = _names(tmp_path)
    names.backfill("s1", str(rollout), "codex-rollout")
    assert names.offered("s1", "x") == []
    names.backfill("s2", str(rollout), "claude-jsonl")
    assert [(n.name, n.source) for n in names.offered("s2", "x")] == [("Not a rollout line", AGENT)]


def test_old_provenance_is_read_as_neutral_and_labelled_by_the_runtime(tmp_path: Path) -> None:
    names = _names(tmp_path)
    names.note("s1", "From before", "claude")  # written by an older daemon
    names.note("s1", "Set by hand", "set in claude")
    names.note("s1", "A thread", "codex")
    assert {n.source for n in names.offered("s1", "x")} == {AGENT, "set in agent"}
    assert source_label(AGENT, "OpenCode") == "OpenCode's title"
    assert source_label("set in claude", "Claude Code") == "set in Claude Code"
    assert source_label(MUXTOWER, None) == "earlier name"
    assert source_label(AGENT, None) == "the agent's title"
    assert source_label("something new", "Codex") == "something new"
