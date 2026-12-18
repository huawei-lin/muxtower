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

TIMEOUT = 120
MAX_OUTPUT = 2 * 1024 * 1024
DISABLED = (
    "hooks",
    "apps",
    "plugins",
    "shell_snapshot",
    "skill_mcp_dependency_install",
    "view_image",
    "goals",
    "image_generation",
    "computer_use",
    "browser_use",
    "shell_tool",
    "multi_agent",
)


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
            or not spec.side_fork
            or runtime.binary != spec.binary
            or not spec.account_home_env
            or not home.is_absolute()
        ):
            raise Unavailable("Side chat is not supported by this runtime.")
        binary = shutil.which(spec.binary, path=os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p)))
        if not binary:
            raise Unavailable("Side chat CLI is unavailable.")
        try:
            with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as stdin:
                cwd = Path(tmp)
                env = {
                    "HOME": tmp,
                    spec.account_home_env: str(home),
                    "PATH": "/usr/bin:/bin",
                    "LANG": "C.UTF-8",
                    "CI": "1",
                }
                if _run([binary, "--version"], env, cwd, stdin, 5).strip() != b"codex-cli 0.177.3":
                    raise Unavailable("Side chat requires a verified CLI version (0.177.3).")
                args = [binary, "exec", "-s", "read-only"]
                if parent:
                    args.extend(["fork", parent])
                args.extend(
                    [
                        "--ephemeral",
                        "--skip-git-repo-check",
                        "--ignore-user-config",
                        "--ignore-rules",
                        "-c",
                        'approval_policy="never"',
                        "-c",
                        'web_search="disabled"',
                    ]
                )
                for feature in DISABLED:
                    args.extend(["--disable", feature])
                stdin.write(payload.encode())
                stdin.seek(0)
                _run([*args, "-o", "reply.txt", "-"], env, cwd, stdin, TIMEOUT)
                with (cwd / "reply.txt").open("rb") as output:
                    answer = output.read(96001).decode().strip()
                if not answer or len(answer) > 24000:
                    raise ValueError
                return answer
        except (OSError, ValueError, subprocess.TimeoutExpired):
            raise Unavailable("The side question did not finish. Nothing was retried.") from None
