"""The concierge's launch stamp: `LAUNCH` and a hash of everything that confines it as it starts (the guard's code
and how its hook runs it, its runtime's `[concierge]` confinement, the tools its guard allows, expanded, and what
else its command line and environment take from its runtime: its binary and `CONCIERGE_LAUNCH`; and the settings its
harness adds beside the guard). A running concierge whose stamp is not the one it would start with now is started
again, once (`lifecycle.ensure`), so any change to its confinement reaches it without anyone having to raise
`LAUNCH`."""

import hashlib
import json
import shlex
import sys
from collections.abc import Callable
from pathlib import Path

from muxtower.errors import Conflict
from muxtower.hooks.guard import GUARD, guard_command
from muxtower.hooks.harnesses import harness
from muxtower.runtimes.spec import CONCIERGE_LAUNCH, Runtime
from muxtower.sessions.service import guarded_tools

# Where the guard's command names files, said the same each time: the stamp is about its shape, not a session.
_TARGET = Path("/{files}/{session}.guard.json")


def guard_shape() -> str:
    """The guard's command line with this daemon's Python and a placeholder file: what changes only when muxtower
    changes how the guard is run (not when a session or the interpreter's path differs)."""
    command = guard_command(_TARGET)
    for python in (shlex.quote(sys.executable), sys.executable):
        command = command.replace(python, "{python}")
    return command


def launch_stamp(launch: int, runtime: Runtime | None, ours: Callable[[], list[str]] | None) -> str:
    """`launch` and a hash of the concierge's confinement on `runtime` (None: a runtime gone, which no running
    concierge's stamp matches)."""
    runtime = runtime.for_concierge() if runtime is not None else None
    if runtime is None or runtime.config.concierge is None:
        return f"{launch}:none"
    table = runtime.config.concierge
    try:
        allowed = guarded_tools(runtime, True, ours)
    except Conflict:
        allowed = None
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
        "allowed": sorted(allowed) if allowed is not None else None,
        # What else goes on its command line or into its environment: the binary, and the shipped launch fields.
        "binary": runtime.config.binary,
        "launch": {k: runtime.config.model_dump(mode="json")[k] for k in CONCIERGE_LAUNCH},
    }
    digest = hashlib.sha256(json.dumps(defined, sort_keys=True).encode()).hexdigest()[:16]
    return f"{launch}:{digest}"
