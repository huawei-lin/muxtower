"""`Session.listing` is part of the API: worked out from the session's marks wherever it is read, whatever was sent."""

from datetime import UTC, datetime
from typing import Any

import pytest

from muxtower.nodes.hub import _parse
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import Capabilities, Listing, Session, StateSource

AT = datetime(2026, 11, 1, 8, tzinfo=UTC)


def sent(**marks: Any) -> dict[str, Any]:
    """A session as a daemon sends it."""
    return Session(
        id="s1", name="Plan the launch", runtime="claude-code", cwd="/srv/acme", source="launched",
        capabilities=Capabilities(screen=True, conversation=True, keys=[], resize=True, terminate=True, rename=True),
        state=AgentState.IDLE, state_source=StateSource.HOOK, matched_rule=None, needs_attention=False, pending=None,
        last_message=None, auto_approve=False, can_auto_approve=True, created_at=AT, updated_at=AT, **marks,
    ).model_dump(mode="json")  # fmt: skip


@pytest.mark.parametrize(
    ("marks", "listing"),
    [({}, "listed"), ({"hidden": True}, "hidden"), ({"archived_at": AT, "hidden": True}, "archived")],
)
def test_it_is_sent_and_a_node_that_does_not_send_it_has_it_all_the_same(marks: dict[str, Any], listing: str) -> None:
    now = sent(**marks)
    assert now["listing"] == listing
    older = {k: v for k, v in now.items() if k != "listing"}
    for raw in (now, older, {**now, "listing": "something newer"}):
        read = _parse([raw], "build-box")["s1"]
        assert read.listing is Listing(listing) and read.model_dump(mode="json")["listing"] == listing
