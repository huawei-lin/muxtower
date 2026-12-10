"""A teammate's prompt is told from the owner's by muxtower's own head on it (`teams/heads.py`), as the
writers put it there (`send_task`, `send_message`): `ConversationItem.team`."""

from muxtower.mcp.sender import headed, sender_label
from muxtower.sessions.models import ConversationItem, ConversationItemKind
from muxtower.teams.heads import TASK, device_label, read_head, session_label


def prompt(text: str) -> ConversationItem:
    return ConversationItem(seq=1, kind=ConversationItemKind.PROMPT, text=text)


def test_a_task_from_a_session_names_it() -> None:
    text = f"{TASK} {session_label('Plan the launch', 'lead (reviews, merges)', 'build-box~a1b2')}] Review the branch"
    team = prompt(text).team
    assert team is not None
    assert (team.via, team.name, team.role, team.session_id) == (
        "task",
        "Plan the launch",
        "lead (reviews, merges)",
        "build-box~a1b2",
    )
    assert text[team.body_at :] == "Review the branch"


def test_a_message_as_send_message_heads_it() -> None:
    text = headed("Looks good\nmerge it", sender_label("docs", None, "c3d4", "phone"), waiting=False, replies=[])
    team = prompt(text).team
    assert team is not None
    assert (team.via, team.name, team.role, team.session_id) == ("message", "docs", None, "c3d4")
    assert text[team.body_at :] == "Looks good\nmerge it"


def test_an_agent_on_a_device_token() -> None:
    team = prompt(f"[muxtower message from {device_label('laptop')}]\nhi").team
    assert team is not None and team.session_id is None and team.name == "laptop"


def test_the_owners_own_words_are_no_teammates() -> None:
    assert prompt("Review the branch").team is None
    assert prompt("[muxtower task from the owner's Inbox] Plan the launch").team is None  # the owner's own item
    assert prompt("[muxtower task from trigger ci] build failed").team is None
    assert prompt("see [muxtower task from x · y] above").team is None
    assert read_head(None) is None


def test_only_prompts_carry_it() -> None:
    text = f"{TASK} {session_label('a', 'b', 'c')}] x"
    assert ConversationItem(seq=1, kind=ConversationItemKind.REPLY, text=text).team is None


def test_kept_as_given_over_the_link() -> None:
    """A node's items reach the hub as JSON: the field read back is the one sent."""
    item = prompt(f"{TASK} {session_label('a', 'b', 'c')}] x")
    again = ConversationItem.model_validate_json(item.model_dump_json())
    assert again.team == item.team
