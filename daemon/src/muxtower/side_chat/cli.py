"""A fresh ephemeral fork per question. Only the final answer leaves this process boundary."""

import os
import selectors
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

from muxtower.agents.home import shipped_spec
from muxtower.errors import Unavailable
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.side_chat.adapters import ADAPTERS

TIMEOUT = 120
MAX_OUTPUT = 2 * 1024 * 1024


def _run(argv: list[str], env: dict[str, str], cwd: Path, stdin: BinaryIO, timeout: int) -> bytes:
    deadline = time.monotonic() + timeout
    with subprocess.Popen(  # noqa: S603 - registered binary, fixed switches, question only on stdin
        argv,
        cwd=cwd,
        env=env,
        stdin=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as child:
        assert child.stdout
        try:
            data = bytearray()
            with selectors.DefaultSelector() as pipes:
                pipes.register(child.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not pipes.select(remaining):
                        raise TimeoutError
                    chunk = os.read(child.stdout.fileno(), 8192)
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > MAX_OUTPUT:
                        raise ValueError
            if child.wait(timeout=max(0, deadline - time.monotonic())):
                raise ValueError
            return bytes(data)
        finally:
            if child.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)


class CliSideChatRunner:
    def ask(self, runtime: RuntimeConfig, home: Path, parent: str | None, payload: str) -> str:
        spec = shipped_spec(runtime.name)
        if (
            not spec
            or runtime.side_fork != spec.side_fork
            or spec.side_fork not in ADAPTERS
            or runtime.account_home_env != spec.account_home_env
            or runtime.login_check != spec.login_check
            or runtime.auth_overrides != spec.auth_overrides
            or runtime.binary != spec.binary
            or not spec.account_home_env
            or not home.is_absolute()
        ):
            raise Unavailable("Side chat is not supported by this runtime.")
        adapter = ADAPTERS[spec.side_fork]
        search = os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p))
        binary = shutil.which(spec.binary, path=search)
        if not binary:
            raise Unavailable("Side chat CLI is unavailable.")
        needed = [
            str(Path(found).parent) for name in adapter.launcher_needs if (found := shutil.which(name, path=search))
        ]
        try:
            with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as stdin:
                cwd = Path(tmp)
                env = {
                    "HOME": tmp,
                    spec.account_home_env: str(home),
                    "PATH": os.pathsep.join(dict.fromkeys([*needed, "/usr/bin", "/bin"])),
                    "LANG": "C.UTF-8",
                    "CI": "1",
                }
                args = [binary, *adapter.arguments(parent, "reply.txt")]
                stdin.write(payload.encode())
                stdin.seek(0)
                _run(args, env, cwd, stdin, TIMEOUT)
                with (cwd / "reply.txt").open("rb") as output:
                    answer = output.read(96001).decode().strip()
                if not answer or len(answer) > 24000:
                    raise ValueError
                return answer
        except (OSError, ValueError, subprocess.TimeoutExpired):
            raise Unavailable("The side question did not finish. Nothing was retried.") from None
