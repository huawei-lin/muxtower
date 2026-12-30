"""Triggers kept on the hub: their specs, hashed secrets, firings and the dedupe keys seen."""

import hashlib
import hmac
import json
import secrets
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from muxtower.errors import Conflict, NotFound
from muxtower.infra.db import Database
from muxtower.sessions.models import ActiveTrigger, TriggerAsk
from muxtower.triggers.models import (
    Approval,
    ApprovalState,
    DeliverAction,
    Firing,
    Origin,
    Trigger,
    TriggerPatch,
    TriggerSpec,
)

SHOWN_FIRINGS = 50  # per trigger, in its log
KEPT_FIRINGS = 500  # per trigger, in the table (the audit log keeps them all)
ARCHIVED_BY = "archived"  # who rejected an agent's trigger whose session was archived before the owner answered


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def content_hash(name: str, instruction: str | None, action: Any) -> str:
    """What an approval binds to: its name, its instruction and its action (where it goes, what it does)."""
    raw = json.dumps({"name": name, "instruction": instruction, "action": action}, sort_keys=True)
    return _hash(raw)


def _content_of(spec: TriggerSpec) -> str:
    """Of the parsed spec, never the stored JSON: a field a later version adds to an action changes nothing."""
    return content_hash(spec.name, spec.instruction, spec.action.model_dump(mode="json"))


def _parsed(name: str, spec: dict[str, Any]) -> TriggerSpec:
    return TriggerSpec.model_validate({**spec, "name": name})


class TriggerStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.changed: Callable[[], object] | None = None  # set by the app: a trigger was made, changed or decided
        self._asks: dict[str, list[TriggerAsk]] | None = None  # by the session that made them; None: read again
        self._active_by_id: dict[str, list[ActiveTrigger]] | None = None
        self._active_by_role: dict[tuple[str, str], list[ActiveTrigger]] | None = None
        self._asks_gen = 0  # raised by each change: an answer read across one is not kept
        self._asks_lock = threading.Lock()  # never held while the database is read (a caller may hold its lock)

    def _touched(self) -> None:
        with self._asks_lock:
            self._asks = None
            self._active_by_id = None
            self._active_by_role = None
            self._asks_gen += 1
        if self.changed is not None:
            self.changed()

    def asks(self, session_id: str) -> list[TriggerAsk]:
        """The triggers `session_id`'s agent made that wait for the owner's approval; read once for every session
        listed, until one changes."""
        with self._asks_lock:
            found, gen = self._asks, self._asks_gen
        if found is None:
            found = {}
            for t in self.all():
                if t.origin.session_id and t.approval.state == "pending":
                    ask = TriggerAsk(id=t.id, name=t.name, instruction=t.instruction)
                    found.setdefault(t.origin.session_id, []).append(ask)
            with self._asks_lock:
                if gen == self._asks_gen:
                    self._asks = found
        return found.get(session_id, [])

    def active_for(self, session_id: str, role: str | None = None, project: str | None = None) -> list[ActiveTrigger]:
        """Enabled, approved deliver triggers targeting `session_id` directly or via `role@project`."""
        with self._asks_lock:
            by_id, by_role, gen = self._active_by_id, self._active_by_role, self._asks_gen
        if by_id is None or by_role is None:
            by_id, by_role = {}, {}
            for t in self.all():
                if not t.enabled or t.approval.state != "approved" or not isinstance(t.action, DeliverAction):
                    continue
                item = ActiveTrigger(id=t.id, name=t.name, instruction=t.instruction)
                target = t.action.to
                by_id.setdefault(target, []).append(item)
                r, at, p = target.rpartition("@")
                if at and r.strip() and p.strip():
                    key = (" ".join(r.split()).lower(), " ".join(p.split()).lower())
                    by_role.setdefault(key, []).append(item)
            with self._asks_lock:
                if gen == self._asks_gen:
                    self._active_by_id, self._active_by_role = by_id, by_role
        direct = by_id.get(session_id, [])
        if not role or not project:
            return direct
        role_key = (" ".join(role.split()).lower(), " ".join(project.split()).lower())
        via_role = by_role.get(role_key, [])
        if not via_role:
            return direct
        seen = {t.id for t in direct}
        return [*direct, *(t for t in via_role if t.id not in seen)]

    # --- triggers ------------------------------------------------------------------------------------

    def _trigger(self, row: Any, last: Any | None) -> Trigger:
        spec = json.loads(row["spec"])
        state: ApprovalState = row["approval"]
        approval = Approval(
            state=state, by=row["approval_by"],
            at=datetime.fromisoformat(row["approval_at"]) if row["approval_at"] else None,
        )  # fmt: skip
        kept, content = row["approved_hash"], _content_of(_parsed(row["name"], spec))
        if state == "approved" and kept is not None and kept != content:
            approval = Approval(state="pending")  # changed since the owner approved it: asked again
        return Trigger(
            id=row["id"], name=row["name"], enabled=bool(row["enabled"]), **spec,
            origin=Origin(kind=row["origin"], session_id=row["origin_session"]), approval=approval, content=content,
            created_at=datetime.fromisoformat(row["created_at"]), updated_at=datetime.fromisoformat(row["updated_at"]),
            last_fired_at=datetime.fromisoformat(last["at"]) if last else None,
            last_outcome=last["outcome"] if last else None,
        )  # fmt: skip

    def _last(self, conn: Any, trigger_id: str) -> Any:
        return conn.execute(
            "SELECT at, outcome FROM trigger_firings WHERE trigger_id = ? ORDER BY id DESC LIMIT 1", (trigger_id,)
        ).fetchone()

    def all(self) -> list[Trigger]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM triggers ORDER BY name").fetchall()
            lasts = conn.execute(
                "SELECT trigger_id, at, outcome FROM trigger_firings WHERE id IN"
                " (SELECT MAX(id) FROM trigger_firings GROUP BY trigger_id)"
            ).fetchall()
        last = {r["trigger_id"]: r for r in lasts}
        return [self._trigger(r, last.get(r["id"])) for r in rows]

    def get(self, trigger_id: str) -> Trigger:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM triggers WHERE id = ?", (trigger_id,)).fetchone()
            if row is None:
                raise NotFound("no such trigger")
            return self._trigger(row, self._last(conn, row["id"]))

    def by_name(self, name: str) -> Trigger:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM triggers WHERE name = ?", (name,)).fetchone()
            if row is None:
                raise NotFound(f"no trigger named {name!r}")
            return self._trigger(row, self._last(conn, row["id"]))

    @staticmethod
    def _spec(spec: TriggerSpec) -> str:
        return json.dumps(spec.model_dump(mode="json", exclude={"name", "enabled"}))

    def create(
        self, spec: TriggerSpec, origin: Origin | None = None, approved_by: str | None = None
    ) -> tuple[Trigger, str]:
        """The new trigger and its secret, which is never kept (only its hash). The owner's (`approved_by`: the
        device) is approved as made; an agent's (`origin`) waits for the owner, pending."""
        origin = origin or Origin()
        trigger_id, secret, now = f"trg_{secrets.token_hex(6)}", secrets.token_urlsafe(32), _now().isoformat()
        approved = approved_by is not None and origin.kind == "owner"
        with self.db.connect() as conn:
            if conn.execute("SELECT 1 FROM triggers WHERE name = ?", (spec.name,)).fetchone():
                raise Conflict(f"a trigger is already named {spec.name!r}")
            conn.execute(
                "INSERT INTO triggers (id, name, enabled, spec, secret_hash, created_at, updated_at, origin,"
                " origin_session, approval, approval_by, approval_at, approved_hash)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (trigger_id, spec.name, int(spec.enabled), self._spec(spec), _hash(secret), now, now, origin.kind,
                 origin.session_id, "approved" if approved else "pending", approved_by if approved else None,
                 now if approved else None, _content_of(spec) if approved else None),
            )  # fmt: skip
        self._touched()
        return self.get(trigger_id), secret

    def update(self, trigger_id: str, patch: TriggerPatch, owner: bool = True) -> Trigger:
        """`owner`: the owner's own change (a device), which keeps an approved trigger approved; anyone else's
        change to its name, instruction or action puts it back to pending."""
        current = self.get(trigger_id)
        data = current.model_dump(include=set(TriggerSpec.model_fields))
        for field in ("name", "enabled", "filter", "dedupe", "rate_per_hour", "action"):
            value = getattr(patch, field)
            if value is not None:
                data[field] = value
        if patch.instruction is not None:
            data["instruction"] = patch.instruction.strip() or None
        if patch.clear_dedupe:
            data["dedupe"] = None
        if patch.clear_rate:
            data["rate_per_hour"] = None
        spec = TriggerSpec.model_validate(data)
        with self.db.connect() as conn:
            taken = conn.execute("SELECT 1 FROM triggers WHERE name = ? AND id != ?", (spec.name, trigger_id))
            if taken.fetchone():
                raise Conflict(f"a trigger is already named {spec.name!r}")
            conn.execute(
                "UPDATE triggers SET name = ?, enabled = ?, spec = ?, updated_at = ? WHERE id = ?",
                (spec.name, int(spec.enabled), self._spec(spec), _now().isoformat(), trigger_id),
            )
            if owner and current.approval.state == "approved":
                conn.execute("UPDATE triggers SET approved_hash = ? WHERE id = ?", (_content_of(spec), trigger_id))
        self._touched()
        return self.get(trigger_id)

    def decide(self, trigger_id: str, state: ApprovalState, by: str, seen: str | None = None) -> Trigger:
        """The owner approves (or rejects) it as it is now: a later change by anyone else asks again. `seen`: its
        `content` as the owner saw it; changed since (Conflict), nothing is decided."""
        with self.db.transaction() as conn:  # read and decided under one lock: nothing changes it in between
            current = self.get(trigger_id)
            if seen is not None and seen != current.content:
                raise Conflict(f"{current.name} changed since you saw it: look at it again before you approve it")
            spec = TriggerSpec.model_validate(current.model_dump(include=set(TriggerSpec.model_fields)))
            conn.execute(
                "UPDATE triggers SET approval = ?, approval_by = ?, approval_at = ?, approved_hash = ? WHERE id = ?",
                (state, by, _now().isoformat(), _content_of(spec), trigger_id),
            )
        self._touched()
        return self.get(trigger_id)

    def settle_archived(self, session_id: str) -> list[Trigger]:
        """Its session archived: the triggers its agent made that wait for the owner are rejected (by
        ARCHIVED_BY), so nothing asks for them any more. Approved ones stay as they are."""
        waiting = [t for t in self.all() if t.origin.session_id == session_id and t.approval.state == "pending"]
        return [self.decide(t.id, "rejected", ARCHIVED_BY) for t in waiting]

    def delete(self, trigger_id: str) -> None:
        self.get(trigger_id)
        with self.db.connect() as conn:
            tables = (("triggers", "id"), ("trigger_firings", "trigger_id"), ("trigger_keys", "trigger_id"))
            for table, column in tables:
                conn.execute(f"DELETE FROM {table} WHERE {column} = ?", (trigger_id,))  # noqa: S608 - fixed names
        self._touched()

    def rename_project(self, old: str, new: str) -> list[str]:
        """A project renamed (`teams/renaming.py`): a trigger delivering to `role@old` delivers to `role@new`
        (the project compared as `send_task` does, without regard to case), and one starting sessions in
        `old` starts them in `new`. The names of the triggers changed."""
        changed: list[str] = []
        with self.db.connect() as conn:
            for row in conn.execute("SELECT id, name, spec, approved_hash FROM triggers ORDER BY name").fetchall():
                spec = json.loads(row["spec"])
                was = _content_of(_parsed(row["name"], spec))
                action = spec.get("action") or {}
                if action.get("kind") == "deliver" and "@" in action.get("to", ""):
                    role, project = action["to"].rsplit("@", 1)
                    if " ".join(project.split()).lower() != old.lower():
                        continue
                    action["to"] = f"{role}@{new}"
                elif action.get("kind") == "start" and action.get("project") == old:
                    action["project"] = new
                else:
                    continue
                # The same target under its new name: what was approved stays approved.
                kept = row["approved_hash"]
                if kept == was:
                    kept = _content_of(_parsed(row["name"], spec))
                conn.execute(
                    "UPDATE triggers SET spec = ?, approved_hash = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(spec), kept, _now().isoformat(), row["id"]),
                )
                changed.append(row["name"])
        if changed:
            self._touched()
        return changed

    def reaim(self, old: str, new: str) -> list[Trigger]:
        """A session that goes on as another (continued in a terminal, `continuing/carry.py`): the triggers its
        agent made are the new one's, and deliver to it where they delivered to the old. What was approved stays
        approved (a system carry, as `rename_project`), what waits still waits. The triggers changed."""
        moved: list[str] = []
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, name, spec, approved_hash FROM triggers WHERE origin = 'agent' AND origin_session = ?",
                (old,),
            ).fetchall()
            for row in rows:
                spec = json.loads(row["spec"])
                was = _content_of(_parsed(row["name"], spec))
                action = spec.get("action") or {}
                if action.get("kind") == "deliver" and action.get("to") == old:
                    action["to"] = new
                kept = row["approved_hash"]
                if kept == was:
                    kept = _content_of(_parsed(row["name"], spec))
                conn.execute(
                    "UPDATE triggers SET spec = ?, origin_session = ?, approved_hash = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(spec), new, kept, _now().isoformat(), row["id"]),
                )
                moved.append(row["id"])
        if moved:
            self._touched()
        return [self.get(trigger_id) for trigger_id in moved]

    def rotate(self, trigger_id: str) -> str:
        self.get(trigger_id)
        secret = secrets.token_urlsafe(32)
        with self.db.connect() as conn:
            conn.execute("UPDATE triggers SET secret_hash = ?, updated_at = ? WHERE id = ?",
                         (_hash(secret), _now().isoformat(), trigger_id))  # fmt: skip
        return secret

    def secret_matches(self, trigger_id: str, secret: str) -> bool:
        """Constant-time; False for an unknown trigger too (which one exists is not told)."""
        with self.db.connect() as conn:
            row = conn.execute("SELECT secret_hash FROM triggers WHERE id = ?", (trigger_id,)).fetchone()
        return bool(row) and hmac.compare_digest(row["secret_hash"], _hash(secret))

    # --- firings and keys ----------------------------------------------------------------------------

    def record(self, firing: Firing) -> Firing:
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO trigger_firings (trigger_id, at, via, key, outcome, target, detail, bytes)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (firing.trigger_id, firing.at.isoformat(), firing.via, firing.key, firing.outcome, firing.target,
                 firing.detail, firing.bytes),
            )  # fmt: skip
            conn.execute(
                "DELETE FROM trigger_firings WHERE trigger_id = ? AND id NOT IN"
                " (SELECT id FROM trigger_firings WHERE trigger_id = ? ORDER BY id DESC LIMIT ?)",
                (firing.trigger_id, firing.trigger_id, KEPT_FIRINGS),
            )
            return firing.model_copy(update={"id": cur.lastrowid})

    def firings(self, trigger_id: str, limit: int = SHOWN_FIRINGS) -> list[Firing]:
        self.get(trigger_id)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_firings WHERE trigger_id = ? ORDER BY id DESC LIMIT ?", (trigger_id, limit)
            ).fetchall()
        return [Firing.model_validate(dict(r)) for r in rows]

    def count_since(self, trigger_id: str, since: datetime, outcomes: tuple[str, ...]) -> int:
        marks = ",".join("?" * len(outcomes))
        with self.db.connect() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM trigger_firings WHERE trigger_id = ? AND at >= ? AND outcome IN ({marks})",  # noqa: S608
                (trigger_id, since.isoformat(), *outcomes),
            ).fetchone()
        return int(row["n"])

    def targets(self, trigger_id: str, outcome: str) -> list[str]:
        """The sessions its firings with this outcome went to (or started), newest first, each once."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT target FROM trigger_firings WHERE trigger_id = ? AND outcome = ? AND target IS NOT NULL"
                " GROUP BY target ORDER BY MAX(id) DESC",
                (trigger_id, outcome),
            ).fetchall()
        return [r["target"] for r in rows]

    def seen(self, trigger_id: str, key: str, days: int) -> bool:
        """Whether the key came within `days` (keys older than that are let go). Not kept by asking: an
        event is remembered (`remember`) only once it goes on to its action."""
        now = _now()
        with self.db.connect() as conn:
            conn.execute("DELETE FROM trigger_keys WHERE trigger_id = ? AND at < ?",
                         (trigger_id, (now - timedelta(days=days)).isoformat()))  # fmt: skip
            found = conn.execute("SELECT 1 FROM trigger_keys WHERE trigger_id = ? AND key = ?", (trigger_id, key))
            return found.fetchone() is not None

    def remember(self, trigger_id: str, key: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO trigger_keys (trigger_id, key, at) VALUES (?, ?, ?)",
                (trigger_id, key, _now().isoformat()),
            )
