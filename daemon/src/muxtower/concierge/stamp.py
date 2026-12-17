"""The concierge's launch stamp: `LAUNCH` and a hash of everything that confines it as it starts (the guard's code
and how its hook runs it, its runtime's `[concierge]` confinement, its `allowed_tools` patterns among them, and what
else its command line and environment take from its runtime: its binary and `CONCIERGE_LAUNCH`; and the settings its
harness adds beside the guard). A running concierge whose stamp is not the one it would start with now is started
again, once (`lifecycle.ensure`), so any change to its confinement reaches it without anyone having to raise
`LAUNCH`.

Not in it: those patterns expanded to muxtower's tools' exact names (`guarded_tools`). A new muxtower tool changes
that expansion, never the confinement: the running concierge's guard file is brought to it in place
(`lifecycle.ConciergeStarts.keep_guard`), and starting it again for that would lose its conversation for nothing.
Until 0.1.339 the stamp held the expansion too (`legacy_stamp`)."""

import hashlib
import json
import shlex
from pathlib import Path

from muxtower.hooks.guard import GUARD, guard_command
from muxtower.hooks.harnesses import harness
from muxtower.runtimes.spec import CONCIERGE_LAUNCH, Runtime

# Where the guard's command names files, said the same each time: the stamp is about its shape, not a session.
_TARGET = Path("/{files}/{session}.guard.json")


def guard_shape() -> str:
    """The guard's command line with this daemon's Python and a placeholder file: what changes only when muxtower
    changes how the guard is run (not when a session or the interpreter's path differs)."""
    from muxtower.updates.install import stable_python

    command = guard_command(_TARGET)
    for python in (shlex.quote(stable_python()), stable_python()):
        command = command.replace(python, "{python}")
    return command


def launch_stamp(launch: int, runtime: Runtime | None) -> str:
    """`launch` and a hash of the concierge's confinement on `runtime` (None: a runtime gone, which no running
    concierge's stamp matches)."""
    return _stamp(launch, runtime, None)


def legacy_stamp(launch: int, runtime: Runtime | None, allowed: list[str] | None) -> str:
    """The stamp a release up to 0.1.339 gave a concierge started on `runtime` whose guard allowed `allowed` (as its
    guard file holds them): its expansion of the patterns was in the hash. A running concierge whose stamp is this
    one was started under today's confinement, and takes today's stamp instead of being started again."""
    return _stamp(launch, runtime, {"allowed": sorted(allowed) if allowed is not None else None})


def _stamp(launch: int, runtime: Runtime | None, legacy: dict[str, object] | None) -> str:
    runtime = runtime.for_concierge() if runtime is not None else None
    if runtime is None or runtime.config.concierge is None:
        return f"{launch}:none"
    table = runtime.config.concierge
    defined = {
        "guard": hashlib.sha256(GUARD.read_bytes()).hexdigest(),
        "command": guard_shape(),
        "hooks": runtime.config.hooks,
        # What its harness's settings add beside the guard (`HookHarness.guarded_settings`).
        "settings": dict(harnessed.guarded_settings) if (harnessed := harness(runtime.config.hooks)) else None,
        "via": table.guard,
        "confine_args": table.confine_args,
        "allowed_tools": table.allowed_tools,
        "reserved_args": table.reserved_args,
        # What else goes on its command line or into its environment: the binary, and the shipped launch fields.
        "binary": runtime.config.binary,
        "launch": {k: runtime.config.model_dump(mode="json")[k] for k in CONCIERGE_LAUNCH},
        **(legacy or {}),
    }
    digest = hashlib.sha256(json.dumps(defined, sort_keys=True).encode()).hexdigest()[:16]
    return f"{launch}:{digest}"
