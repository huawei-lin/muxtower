"""Feature settings changed from the app (`catalog.py`), kept in the database: over the defaults, under
the config file. A key the config file (or the environment) sets is the file's: shown as set there and
not changed here, so the two never disagree.

Stored values are put into the daemon's `Settings` when it starts, before anything reads them; a change
to a `now` setting is also put into the running daemon at once (the services read it each time), one to
a `restart` setting waits for the next start and says so (`pending`).

Launch settings are kept per runtime (`launch.mode`, `launch.args.<runtime>`). The keys from before
(`launch.claude_code_mode`, …: `config.OLD_LAUNCH_KEYS`) are taken as aliases when written, and kept in step
when the new ones are saved, so a daemon downgraded (or an older hub writing to this node) still finds them.
Where both are stored, the one written last counts: an older daemon may have changed the old key since."""

import json
import logging
import shlex
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from muxtower.config import Settings
from muxtower.errors import Conflict, Invalid
from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.runtimes.models import ModeInfo
from muxtower.settings.catalog import ARGS_PREFIX, BY_KEY, FIELDS, args_field
from muxtower.settings.catalog import Field as CatalogField
from muxtower.settings.models import SettingView, Source
from muxtower.settings.old_keys import MODE_KEY, aliased, folded, in_step, old_keys_for

logger = logging.getLogger("muxtower.settings")


def _get(settings: Settings, key: str) -> Any:
    table, name, *sub = key.split(".", 2)
    value = getattr(getattr(settings, table), name)
    return list(value.get(sub[0], [])) if sub else value


def _put(settings: Settings, key: str, value: Any) -> None:
    table, name, *sub = key.split(".", 2)
    section = getattr(settings, table)
    if sub:  # one runtime's entry of a table (`launch.args.<runtime>`)
        entries = dict(getattr(section, name))
        if value:
            entries[sub[0]] = value
        else:
            entries.pop(sub[0], None)
        value = entries
    setattr(section, name, value)


class SettingsService:
    def __init__(
        self, settings: Settings, db: Database, audit: AuditLog | None = None,
        runtime_modes: dict[str, list[ModeInfo]] | None = None,
        labels: Callable[[], dict[str, str]] = dict,
        defaults: dict[str, Callable[[], Any]] | None = None,
        choices: dict[str, Callable[[], dict[str, str]]] | None = None,
        switch_on: dict[str, Callable[[], str | None]] | None = None,
        hidden: dict[str, Callable[[], bool]] | None = None,
        label_of: dict[str, Callable[[], str | None]] | None = None,
        usable: dict[str, Callable[[], set[str]]] | None = None,
        notes: dict[str, Callable[[], str]] | None = None,
        offers: dict[str, Callable[["SettingsService"], bool]] | None = None,
    ) -> None:  # fmt: skip
        self.settings = settings
        self.runtime_modes = runtime_modes or {}
        self.modes = {name: [m.id for m in modes] for name, modes in self.runtime_modes.items()}
        self.labels = labels  # each runtime's label, by name
        self.from_runtimes = defaults or {}  # a default the runtimes give (`triggers.start_mode`), by key
        self.choices_of = choices or {}  # a choice's choices the runtimes give (value → label), by key
        self.switch_on_of = switch_on or {}  # what turning a switch_off choice on picks here, by key
        self.hidden_of = hidden or {}  # whether a setting has nothing to choose now, by key
        self.label_of = label_of or {}  # a label the runtimes give (None: the catalog's), by key
        # Of a choice's choices, those a change may pick now (installed, signed in), by key. One set before stays
        # (a lapsed login does not unset it), and is listed while it is the value.
        self.usable_of = usable or {}
        self.notes = notes or {}
        self.offers_of = offers or {}  # whether a setting is offered now (`SettingView.offer`), by key
        self.db = db
        self.audit = audit or AuditLog(db)
        self.defaults = Settings()
        for key, value in self._stored().items():
            if self._field(key) and not self.locked(key):
                try:  # launch.mode: each entry this daemon cannot use is dropped below, not the whole table
                    _put(settings, key, self._valid(key, value, strict=key != MODE_KEY))
                except Invalid as exc:  # a value this version no longer takes: the default (or the file's) stays
                    logger.warning("ignoring the stored %s", exc)
        for dropped in settings.launch.without(self.modes):
            logger.warning("%s: no such runtime here, or a mode it does not have: left out", dropped)
        self.running = {f.key: _get(settings, f.key) for f in self.fields()}  # as the daemon started
        self.listeners: list[Callable[[str, Any], None]] = []  # (key, value now) after a `now` setting changes

    def fields(self) -> list[CatalogField]:
        """The catalog, with a `launch.args.<runtime>` for each runtime of this daemon after `launch.mode`."""
        labels = self.labels()
        listed = []
        for field in FIELDS:
            listed.append(field)
            if field.key == MODE_KEY:
                listed += [args_field(runtime, labels.get(runtime, runtime)) for runtime in self.modes]
        return listed

    def _field(self, key: str) -> CatalogField | None:
        if key.startswith(ARGS_PREFIX):
            runtime = key.removeprefix(ARGS_PREFIX)
            return args_field(runtime, self.labels().get(runtime, runtime)) if runtime in self.modes else None
        return BY_KEY.get(key)

    def _field_of(self, key: str) -> CatalogField:
        """The setting `key` names, or Invalid: not one the app changes."""
        field = self._field(key)
        if field is None:
            raise Invalid(f"{key} is not a setting the app changes")
        return field

    def locked(self, key: str) -> bool:
        """Set in the config file (or the environment): under its own key, or one it had before."""
        by_file = self.settings.set_by_file
        keys = old_keys_for(self.modes)
        return key in by_file or any(new == key and old in by_file for old, (new, _, _) in keys.items())

    def explicit(self, key: str) -> tuple[bool, Any, str | None]:
        """Whether `key` is set (by the config file or the environment, else by a stored change), its value, and
        who stored it (None: the file). Not set: the default applies, computed where the runtimes give one."""
        if self.locked(key):
            return True, _get(self.settings, key), None
        with self.db.connect() as conn:
            row = conn.execute("SELECT value, updated_by FROM settings_values WHERE key = ?", (key,)).fetchone()
        return (True, json.loads(row["value"]), row["updated_by"]) if row else (False, self._default(key), None)

    def views(self) -> list[SettingView]:
        stored = self._stored()
        return [self._view(f, stored) for f in self.fields()]

    def change(self, values: dict[str, Any], actor: str) -> list[SettingView]:
        """Sets each (None: back to its default), all or none: an unknown key, one the config file sets
        or a value it does not take changes nothing. An old launch key stands for its new one."""
        checked: dict[str, Any] = {}
        runtimes = self.modes
        for key, value in aliased(values, self.settings.launch.mode, runtimes).items():
            field = self._field_of(key)
            if self.locked(key):
                raise Conflict(f"{key} is set in the config file; change it there")
            if field.kind in ("text", "multiline") and isinstance(value, str) and not value.strip():
                value = None  # an empty box: its default
            if field.kind == "args" and isinstance(value, str):
                try:
                    value = shlex.split(value) or None  # as a shell would split it; empty: the default
                except ValueError as exc:
                    raise Invalid(f"{key}: {exc}") from exc
            if field.kind == "args" and value == []:
                value = None
            checked[key] = None if value is None else self._valid(key, value)
            # One set before stays allowed (saved again unchanged while its login has lapsed).
            usable = self.usable_of.get(key)
            if (
                usable
                and checked[key] is not None
                and checked[key] != _get(self.settings, key)
                and checked[key] not in usable()
            ):
                raise Invalid(f"{key}: {checked[key]!r} cannot be used here now (not installed, or not signed in)")
        for key in list(checked):  # what goes back to its default with it, unless given too
            for cleared in self._field_of(key).clears:
                if cleared not in checked and self.locked(cleared):
                    raise Conflict(
                        f"{key} cannot change while {cleared} is set in the config file (it would keep that "
                        f"value on the new one): change or remove {cleared} there first"
                    )
                checked.setdefault(cleared, None)
        now = datetime.now(UTC).isoformat()
        with self.db.connect() as conn:
            for key, value in {**checked, **in_step(checked, runtimes)}.items():
                if value is None:
                    conn.execute("DELETE FROM settings_values WHERE key = ?", (key,))
                else:
                    conn.execute(
                        "INSERT INTO settings_values (key, value, updated_at, updated_by) VALUES (?, ?, ?, ?)"
                        " ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at,"
                        " updated_by = excluded.updated_by",
                        (key, json.dumps(value), now, actor),
                    )
        for key, value in checked.items():
            effective = self._default(key) if value is None else value
            if self._field_of(key).applies == "now":
                _put(self.settings, key, _get(self.defaults, key) if value is None else value)
                self.running[key] = effective
                for listener in self.listeners:
                    listener(key, effective)
            self.audit.record(actor, "settings", None, f"{key}={json.dumps(value)}")
        return self.views()

    def _valid(self, key: str, value: Any, strict: bool = True) -> Any:
        """The value as the setting takes it (e.g. "30" for a number), or Invalid saying why not. `strict`
        (all but launch.mode as the daemon starts): a per_runtime entry this daemon cannot use is refused."""
        table, name, *sub = key.split(".", 2)
        per_runtime = not sub and self._field_of(key).kind == "per_runtime"
        if per_runtime and not isinstance(value, dict):
            raise Invalid(f"{key}: a mode for each runtime named")
        section = getattr(self.defaults, table)
        given = {**getattr(section, name), sub[0]: value} if sub else value
        try:
            checked = type(section).model_validate({**section.model_dump(), name: given})
        except ValidationError as exc:
            raise Invalid(f"{key}: {exc.errors()[0]['msg']}") from exc
        result = getattr(checked, name)
        if sub:
            if sub[0] not in result:  # dropped as no list of words (`LaunchSettings`)
                raise Invalid(f"{key}: not a list of words")
            return result[sub[0]]
        if key in self.choices_of and result not in (given_choices := self.choices_of[key]()):
            raise Invalid(f"{key}: no {result!r} here (there are: {', '.join(given_choices)})")
        if per_runtime and strict and len(result) != len(value):  # an entry dropped as no mode name (`LaunchSettings`)
            raise Invalid(f"{key}: a mode name for each runtime")
        if per_runtime and strict:
            modes = self.modes
            for runtime, mode in result.items():
                if runtime not in modes:
                    raise Invalid(f"{key}: no runtime {runtime!r} here (there are: {', '.join(sorted(modes))})")
                allowed = ["agent", *modes[runtime]] if key == MODE_KEY else modes[runtime]
                if mode not in allowed:
                    known = ", ".join(modes[runtime]) or "none"
                    raise Invalid(f"{key}: {runtime} has no permission mode {mode!r} (it has: {known})")
        return result.value if hasattr(result, "value") else result

    def _default(self, key: str) -> Any:
        given = self.from_runtimes.get(key)
        return given() if given else _get(self.defaults, key)

    def _stored(self) -> dict[str, Any]:
        """What the app set, by key, the old launch keys folded into the new ones (the one written last)."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT key, value, updated_at FROM settings_values").fetchall()
        found = {row["key"]: (json.loads(row["value"]), row["updated_at"]) for row in rows}
        return folded(found, self.modes)

    def _view(self, field: CatalogField, stored: dict[str, Any]) -> SettingView:
        key = field.key
        default = self._default(key)
        if self.locked(key):
            source: Source = "config_file"
            value = _get(self.settings, key)
        elif key in stored:
            # Launch drops unknown modes at startup. Do not offer or resubmit them with another agent’s choice.
            source, value = "app", dict(self.settings.launch.mode) if key == MODE_KEY else stored[key]
        else:
            source, value = "default", default
        per_runtime = field.kind == "per_runtime"
        label = (self.label_of[key]() if key in self.label_of else None) or field.label
        given = self.choices_of[key]() if key in self.choices_of else None
        if given is not None and key in self.usable_of:
            can = self.usable_of[key]()
            given = {k: v for k, v in given.items() if k in can or k == value}
        note = self.notes[key]() if key in self.notes else ""
        return SettingView(
            key=key, section=field.section, label=label, help=note or field.help, kind=field.kind,
            choices=list(given or field.choices), choice_labels=list(given.values() if given else field.labels),
            runtime_modes=self.runtime_modes if per_runtime else {},
            runtime_choices=self.modes if per_runtime else {}, runtime_labels=self.labels() if per_runtime else {},
            value=value, default=default, source=source, applies=field.applies,
            pending=field.applies == "restart" and value != self.running.get(key), hub_only=field.hub_only,
            group=field.group, more=field.more and not note, switch_off=field.switch_off, switch_none=field.switch_none,
            switch_on=self.switch_on_of[key]() if key in self.switch_on_of else None,
            hidden=self.hidden_of[key]() if key in self.hidden_of else False,
            offer=self.offers_of[key](self) if key in self.offers_of else False,
        )  # fmt: skip
