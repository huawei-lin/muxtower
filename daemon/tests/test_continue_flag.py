"""Continue in terminal resumes with the runtime whose TOML says `continues_remote_control`, exactly one, else
the feature is off, logged (`continuing/place.py` continuing_runtime)."""

from pathlib import Path

import pytest

from muxtower.continuing.place import continuing_runtime
from muxtower.runtimes.spec import load_runtimes
from tests.test_continue_terminal import _app, _port


def test_the_one_runtime_that_continues_remote_control_is_the_one(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", "muxtower.continuing")
    assert continuing_runtime(load_runtimes(None), log=True) == "claude-code"
    assert "Continue in terminal is off" not in caplog.text


def test_none_or_two_turn_it_off_with_a_log(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", "muxtower.continuing")
    (tmp_path / "claude-code.toml").write_text(
        'name = "claude-code"\nbinary = "claude"\ncontinues_remote_control = false\n'
    )
    assert continuing_runtime(load_runtimes(tmp_path), log=True) is None
    assert "no runtime continues Remote Control" in caplog.text
    (tmp_path / "claude-code.toml").unlink()
    (tmp_path / "codex.toml").write_text('name = "codex"\nbinary = "codex"\ncontinues_remote_control = true\n')
    assert continuing_runtime(load_runtimes(tmp_path), log=True) is None
    assert "more than one runtime continues Remote Control (" in caplog.text


def test_a_runtime_that_cannot_resume_does_not_continue(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    (tmp_path / "claude-code.toml").write_text('name = "claude-code"\nbinary = "claude"\nresume = []\n')
    runtimes = load_runtimes(tmp_path)
    assert not runtimes["claude-code"].config.continues_remote_control
    assert "ignoring continues_remote_control in runtime file claude-code.toml" in caplog.text
    assert continuing_runtime(runtimes) is None


def test_off_it_is_offered_for_no_session(tmp_path: Path) -> None:
    app, _ = _app(tmp_path, _port())
    assert app.state.continuer.runtime == "claude-code"
    app.state.continuer.runtime = None
    by_id = {s.id: s for s in app.state.directory.list()}
    assert not by_id["cse_desk"].capabilities.continue_terminal
