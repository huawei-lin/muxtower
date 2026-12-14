from typing import Literal

from pydantic import BaseModel, Field, TypeAdapter

from muxtower.runtimes.models import ATTENTION_STATES, AgentState

# RFC 8291 section 4: 4096 bytes minus 103 bytes of aes128gcm overhead.
MAX_PUSH_BYTES = 3993
_json_string = TypeAdapter(str)


class VapidKey(BaseModel):
    public_key: str


class SubscriptionKeys(BaseModel):
    p256dh: str
    auth: str


class Subscribe(BaseModel):
    endpoint: str = Field(pattern=r"^https://")
    keys: SubscriptionKeys
    client_ref: str = Field(max_length=100, description="opaque; echoed in every push (the app's daemon id)")
    states: list[AgentState] = Field(default_factory=lambda: sorted(ATTENTION_STATES))
    done: bool = Field(default=True, description="also notify when a session finishes a turn")
    muted: list[str] = Field(default_factory=list, description="session ids that never notify")


class Subscription(BaseModel):
    id: str
    client_ref: str
    states: list[AgentState]
    done: bool = True
    muted: list[str]


class PushPayload(BaseModel):
    client_ref: str
    daemon_name: str
    sent_at: float  # daemon epoch seconds, captured before checking which sessions settled
    session_id: str | None = Field(
        default=None,
        description="none for news of the daemon itself; a `trigger_approval`'s is the session that made the trigger "
        "(opened by a tap; its tag stays the trigger's)",
    )
    session_name: str | None = None
    state: AgentState | None = None
    kind: Literal[
        "attention",
        "done",
        "login",
        "recovery",
        "trigger",
        "trigger_approval",
        "inbox",
        "plan_usage",
        "fresh_start",
        "ended",
        "team_trust",
        "undelivered",
        "clear",
    ] = Field(
        description="a session needs the owner, or finished a turn; the daemon's Claude login expired; a "
        "restart interrupted sessions there; a trigger's news (`trigger`: its name); an agent's trigger waits for "
        "the owner's approval (`trigger_approval`, `trigger`: its name); an Inbox item fell due "
        "(`inbox_item`); a Claude or Codex plan is rate-limited; a fresh start of a session failed (`fresh_start`, "
        "`session_id`); a session ended on its own just after the owner declined its prompt, or at its trust "
        "prompt (`ended`, `session_id`: no longer listed); muxtower trusted a folder of the team's repository for "
        "the owner (`team_trust`, `session_id`); a team task to a session could not be delivered and its sender "
        "cannot be told (`undelivered`, `session_id`: the receiver); clear: only `settled` (the device clears them by "
        "showing a quiet notice under each tag and closing it, and keeps one where none of its own would stay)"
    )
    trigger: str | None = Field(
        default=None, description="the trigger a `trigger` or `trigger_approval` push is about: one per name"
    )
    inbox_item: int | None = Field(default=None, description="the Inbox item an `inbox` push is about: one per item")
    plan_account: str | None = Field(
        default=None,
        description="the account a `plan_usage` push is about (`<provider>:<key>`): one per account, shown under "
        "`plan_usage:<plan_account>`; an older app shows them all under `plan_usage`",
    )
    title: str
    body: str
    settled: list[str] = Field(
        default_factory=list,
        description="notifications that can go, by their tag after the daemon's ref: sessions notified about "
        "before, seen or answered since; the daemon's own notices settled since (`login`, `plan_usage`, "
        "`plan_usage:<plan_account>`, `recovery`, `inbox:<id>`, `trigger:<name>`, `trigger_approval:<name>`)",
    )

    def fit_settled(self, candidates: list[str]) -> str:
        """Fill self.settled with whole IDs in priority order, then return the UTF-8-budgeted JSON."""
        self.settled = []
        remaining = MAX_PUSH_BYTES - len(self.model_dump_json().encode())
        for sid in candidates:
            size = len(_json_string.dump_json(sid)) + bool(self.settled)  # comma after the first
            if size <= remaining:
                self.settled.append(sid)
                remaining -= size
        return self.model_dump_json()
