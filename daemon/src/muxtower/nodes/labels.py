"""The owner's label for each machine (the hub's own and its nodes'), kept on the hub. A machine's name stays its key
(session ids `name~…`, routing, config, the audit); the label is only what is shown, the name when there is none.
A label is unique, and never another machine's name, so either one, given to an MCP tool, means one machine."""

import threading
from collections.abc import Iterable

from muxtower.errors import Conflict, Invalid, NotFound
from muxtower.infra.db import Database
from muxtower.sessions.name_rules import plain_name

MAX_LABEL = 40


class MachineLabels:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._lock = threading.Lock()
        with db.connect() as conn:
            rows = conn.execute("SELECT machine, label FROM machine_labels").fetchall()
        self._labels = {r["machine"]: r["label"] for r in rows}

    def all(self) -> dict[str, str]:
        with self._lock:
            return dict(self._labels)

    def label(self, machine: str | None) -> str | None:
        """Its label (the name matched as `nodes/processes.py` matches one: case ignored); None: none set."""
        if not machine:
            return None
        with self._lock:
            found = self._labels.get(machine)
            if found is None:
                found = next((v for k, v in self._labels.items() if k.lower() == machine.lower()), None)
            return found

    def shown(self, machine: str) -> str:
        return self.label(machine) or machine

    def resolve(self, given: str, machines: Iterable[str]) -> str | None:
        """The machine a name or a label means (case ignored), or None."""
        wanted = given.strip().removeprefix("@").lower()
        known = list(machines)
        if found := next((m for m in known if m.lower() == wanted), None):
            return found
        labels = self.all()
        return next((m for m in known if (labels.get(m) or "").lower() == wanted), None)

    def set(self, machine: str, label: str | None, machines: Iterable[str]) -> tuple[str | None, str | None]:
        """Sets (None or the name itself: clears) a known machine's label: (old, new)."""
        known = list(machines)
        if machine not in known:
            raise NotFound(f"no machine named {machine}")
        new = " ".join(label.split()) if label is not None else None
        if new is not None:
            if not new or len(new) > MAX_LABEL:
                raise Invalid(f"a label is 1 to {MAX_LABEL} characters")
            try:
                plain_name(new)
            except ValueError as exc:
                raise Invalid(str(exc)) from None
            if new == machine:
                new = None
        with self._lock:
            if new is not None:
                for other in known:
                    if other == machine:
                        continue
                    held = self._labels.get(other)
                    holder = f"{held} ({other})" if held else other
                    if other.lower() == new.lower():
                        raise Conflict(f"{new} is the name of another machine: {holder}")
                    if (held or "").lower() == new.lower():
                        raise Conflict(f"{new} is already the label of another machine: {holder}")
            old = self._labels.get(machine)
            with self.db.connect() as conn:
                if new is None:
                    conn.execute("DELETE FROM machine_labels WHERE machine = ?", (machine,))
                else:
                    conn.execute(
                        "INSERT INTO machine_labels (machine, label) VALUES (?, ?) "
                        "ON CONFLICT(machine) DO UPDATE SET label = excluded.label",
                        (machine, new),
                    )
            if new is None:
                self._labels.pop(machine, None)
            else:
                self._labels[machine] = new
            return old, new

    def keep_only(self, machines: Iterable[str]) -> list[str]:
        """At start: forgets the labels of machines that are no more (the hub's name changed in its config, a node
        removed while this was down). Returns their names."""
        known = set(machines)
        with self._lock:
            gone = sorted(m for m in self._labels if m not in known)
        for machine in gone:
            self.forget(machine)
        return gone

    def forget(self, machine: str) -> None:
        """A node removed: its label goes with it (joined again, it starts with its name)."""
        with self._lock:
            self._labels.pop(machine, None)
            with self.db.connect() as conn:
                conn.execute("DELETE FROM machine_labels WHERE machine = ?", (machine,))
