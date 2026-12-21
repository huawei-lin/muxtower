"""Old session snapshots can advertise side chat without identifying a thread."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from muxtower.sessions.models import Session
from tests.test_nodes import nodes, report


@pytest.mark.parametrize("value", [True, False, None, "thread-key"])
def test_archived_session_requires_a_real_thread_key(value: bool | str | None) -> None:
    raw = report(id="old")
    raw["capabilities"]["side_chat"] = value
    session = Session.model_validate_json(json.dumps(raw))
    expected = value if isinstance(value, str) else None
    assert session.capabilities.side_chat == expected
    assert session.model_dump(mode="json")["capabilities"]["side_chat"] == expected


def test_legacy_reporting_node_keeps_all_sessions(tmp_path: Path) -> None:
    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("worker")
    old, disabled, missing = (report(id=sid) for sid in ("old", "disabled", "missing"))
    old["capabilities"]["side_chat"] = True
    disabled["capabilities"]["side_chat"] = False
    missing["capabilities"].pop("side_chat", None)
    hub.on_event(name, "sessions", [old, disabled, missing])
    views = {s.id: s.capabilities.side_chat for s in source.views()}
    assert views == {"worker~old": None, "worker~disabled": None, "worker~missing": None}


def test_an_invalid_thread_object_still_fails_validation() -> None:
    raw = report(id="bad")
    raw["capabilities"]["side_chat"] = {"unexpected": True}
    with pytest.raises(ValidationError, match="side_chat"):
        Session.model_validate(raw)
