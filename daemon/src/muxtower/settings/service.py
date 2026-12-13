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
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from muxtower.config import OLD_LAUNCH_KEYS, Settings
from muxtower.errors import Conflict, Invalid
from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.settings.catalog import ARGS_PREFIX, BY_KEY, FIELDS, args_field
from muxtower.settings.catalog import Field as CatalogField

logger = logging.getLogger("muxtower.settings")

Source = Literal["default", "app", "config_file"]
MODE_KEY = "launch.mode"
# Each old key: (the new key it stands for, the runtime it names, "mode" or "args").
OLD_KEYS = {
    f"launch.{old}": (MODE_KEY if part == "mode" else f"{ARGS_PREFIX}{runtime}", runtime, part)
    for runtime, keys in OLD_LAUNCH_KEYS.items()
    for part, old in zip(("mode", "args"), keys, strict=True)
}


class SettingView(BaseModel):
    key: str = Field(description="dotted, as in the config file: `recovery.mode` is `[recovery] mode`")
    section: str
    label: str
    help: str
    kind: Literal["choice", "bool", "number", "text", "args", "multiline", "per_runtime"]
    choices: list[str]
    choice_labels: list[str] = Field(
        default_factory=list, description="what to show for each of `choices`, in order; empty: the choices themselves"
    )
    runtime_choices: dict[str, list[str]] = Field(
        default_factory=dict, description="per_runtime: each runtime's choices (its permission modes); value maps some"
    )
    runtime_labels: dict[str, str] = Field(
        default_factory=dict, description="per_runtime: each runtime's label (RuntimeInfo.label), to show for its name"
    )
    value: Any = Field(description="what applies: once the daemon restarts, where `pending`")
    default: Any
    source: Source = Field(description="config_file: set there, and not changed from the app")
    applies: Literal["now", "restart"]
    pending: bool = Field(description="changed since the daemon started: applies when it restarts")
    hub_only: bool = Field(default=False, description="acts only on the hub: a node's settings leave it out")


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
        modes: Callable[[], dict[str, list[str]]] = dict,
        labels: Callable[[], dict[str, str]] = dict,
        defaults: dict[str, Callable[[], Any]] | None = None,
        choices: dict[str, Callable[[], dict[str, str]]] | None = None,
    ) -> None:  # fmt: skip
        self.settings = settings
        self.modes = modes  # each runtime's permission mode ids, least to most permissive: a per_runtime's choices
        self.labels = labels  # each runtime's label, by name
        self.from_runtimes = defaults or {}  # a default the runtimes give (`triggers.start_mode`), by key
        self.choices_of = choices or {}  # a choice's choices the runtimes give (value → label), by key
        self.db = db
        self.audit = audit or AuditLog(db)
        self.defaults = Settings()
        for key, value in self._stored().items():
            if self._field(key) and not self.locked(key):
                try:  # launch.mode: each entry this daemon cannot use is dropped below, not the whole table
                    _put(settings, key, self._valid(key, value, strict=key != MODE_KEY))
                except Invalid:
                    pass  # a value this version no longer takes: the default (or the file's) stays
        for dropped in settings.launch.without(modes()):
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
                listed += [args_field(runtime, labels.get(runtime, runtime)) for runtime in self.modes()]
        return listed

    def _field(self, key: str) -> CatalogField | None:
        if key.startswith(ARGS_PREFIX):
            runtime = key.removeprefix(ARGS_PREFIX)
            return args_field(runtime, self.labels().get(runtime, runtime)) if runtime in self.modes() else None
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
        return key in by_file or any(new == key and old in by_file for old, (new, _, _) in OLD_KEYS.items())

    def views(self) -> list[SettingView]:
        stored = self._stored()
        return [self._view(f, stored) for f in self.fields()]

    def change(self, values: dict[str, Any], actor: str) -> list[SettingView]:
        """Sets each (None: back to its default), all or none: an unknown key, one the config file sets
        or a value it does not take changes nothing. An old launch key stands for its new one."""
        checked: dict[str, Any] = {}
        for key, value in self._aliased(values).items():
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
        now = datetime.now(UTC).isoformat()
        with self.db.connect() as conn:
            for key, value in {**checked, **self._in_step(checked)}.items():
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

    def _aliased(self, values: dict[str, Any]) -> dict[str, Any]:
        """`values` with each old launch key as its new one; where both are given, the new one."""
        out: dict[str, Any] = {}
        for key, value in values.items():
            if key not in OLD_KEYS:
                continue
            new, runtime, part = OLD_KEYS[key]
            if part == "args":
                out[new] = value
                continue
            modes = dict(out.get(MODE_KEY) or self.settings.launch.mode)
            if value is None or value == "agent":
                modes.pop(runtime, None)
            else:
                modes[runtime] = value
            out[MODE_KEY] = modes or None
        out.update({key: value for key, value in values.items() if key not in OLD_KEYS})
        return out

    def _in_step(self, checked: dict[str, Any]) -> dict[str, Any]:
        """The old keys, kept in step with what is saved (`config.OLD_LAUNCH_KEYS`)."""
        old: dict[str, Any] = {}
        for old_key, (new, runtime, part) in OLD_KEYS.items():
            if new in checked:
                value = checked[new]
                old[old_key] = (value or {}).get(runtime) if part == "mode" else value
        return old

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
            modes = self.modes()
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
        stored = {key: value for key, (value, _) in found.items() if key not in OLD_KEYS}
        for old_key, (new, runtime, part) in OLD_KEYS.items():
            if old_key not in found:
                continue
            value, at = found[old_key]
            if new in found and found[new][1] >= at:
                continue  # saved since (or with it, in step)
            if part == "args":
                stored[new] = value
            else:
                stored[new] = {**(stored.get(new) or {}), runtime: value}
        return stored

    def _view(self, field: CatalogField, stored: dict[str, Any]) -> SettingView:
        key = field.key
        default = self._default(key)
        if self.locked(key):
            source: Source = "config_file"
            value = _get(self.settings, key)
        elif key in stored:
            source, value = "app", stored[key]
        else:
            source, value = "default", default
        per_runtime = field.kind == "per_runtime"
        given = self.choices_of[key]() if key in self.choices_of else None
        return SettingView(
            key=key, section=field.section, label=field.label, help=field.help, kind=field.kind,
            choices=list(given or field.choices), choice_labels=list(given.values() if given else field.labels),
            runtime_choices=self.modes() if per_runtime else {}, runtime_labels=self.labels() if per_runtime else {},
            value=value, default=default, source=source, applies=field.applies,
            pending=field.applies == "restart" and value != self.running.get(key), hub_only=field.hub_only,
        )  # fmt: skip
