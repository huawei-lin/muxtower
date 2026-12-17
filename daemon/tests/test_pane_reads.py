"""A process observation lives only as long as one pane's synchronous monitor queries."""

import json
from pathlib import Path

import pytest

from muxtower.infra.pane_reads import process_snapshot
from muxtower.sessions.claude_processes import ClaudeProcesses


def test_a_pane_lookup_is_shared_only_inside_one_observation(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    child = proc / "100" / "task" / "100" / "children"
    child.parent.mkdir(parents=True)
    child.write_text("")
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    for pid in (200, 300):
        (sessions / f"{pid}.json").write_text(json.dumps({"pid": pid, "bridgeSessionId": f"session_{pid}"}))
    reader = ClaudeProcesses(tmp_path, proc)
    with process_snapshot():
        assert reader.remote_id(100) is None
        child.write_text("200")
        assert reader.remote_id(100) is None
    with pytest.raises(RuntimeError), process_snapshot():
        assert reader.remote_id(100) == "cse_200"
        assert ClaudeProcesses(tmp_path / "other", proc).remote_id(100) is None
        child.write_text("300")
        assert reader.remote_id(100) == "cse_200"
        raise RuntimeError
    assert reader.remote_id(100) == "cse_300"
    child.write_text("")
    assert reader.remote_id(100) is None
