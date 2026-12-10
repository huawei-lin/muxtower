"""Data-driven side chat runner driven by each runtime's `[side_chat]` TOML configuration.

Runs the session's own agent CLI out-of-band (never touching tmux, the live conversation, or modifying
project files), preferring an ephemeral fork of the live session when `fork_args` and `agent_id` are
available, with TMUX/MUXTOWER environment variables stripped and the session's account binding applied
when present."""

import os
import subprocess
import tempfile
from pathlib import Path

from muxtower.agents.account_launch import AccountLaunch
from muxtower.agents.account_models import AccountBinding
from muxtower.errors import Conflict, Unavailable
from muxtower.runtimes.spec import RuntimeConfig

MAX_OUTPUT = 24_000


class SideChatCommandFailed(Unavailable):
    """The CLI ran but exited non-zero or returned no text (safe to fall back from fork mode)."""


def _substitute(args: list[str], values: dict[str, str]) -> list[str]:
    out = []
    for item in args:
        replaced = item
        for key, value in values.items():
            replaced = replaced.replace(f"{{{key}}}", value)
        out.append(replaced)
    return out


class CliSideChatRunner:
    """Runs a runtime's configured `[side_chat]` CLI command in the session's folder or a temp directory."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = base_dir

    def ask(
        self,
        runtime: RuntimeConfig,
        instructions: str,
        payload: str,
        *,
        account: AccountBinding | None = None,
        cwd: Path | None = None,
        agent_id: str | None = None,
    ) -> str:
        spec = runtime.side_chat
        if spec is None:
            raise Conflict(f"side chat is not configured for {runtime.name}")
        if self.base_dir is not None:
            self.base_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.base_dir) as tmp:
            tmpdir = Path(tmp)
            output_file = tmpdir / "reply.txt"
            workdir = cwd if cwd is not None and cwd.is_dir() else tmpdir
            use_fork = bool(agent_id and spec.fork_args)
            template = spec.fork_args if use_fork and spec.fork_args is not None else spec.args
            input_mode = (spec.fork_input or spec.input) if use_fork else spec.input
            combined = f"{instructions}\n\n{payload}"
            values = {
                "instructions": instructions,
                "prompt": combined,
                "output_file": str(output_file),
                "agent_id": agent_id or "",
            }
            argv = [runtime.binary, *_substitute(template, values)]
            env = {k: v for k, v in os.environ.items() if not k.startswith(("TMUX", "MUXTOWER_"))}
            if account is not None and runtime.account_home_env and runtime.login_check:
                argv = AccountLaunch.apply(runtime, account, env, argv)
            if input_mode == "stdin":
                stdin_text: str | None = payload
            elif input_mode == "stdin_combined":
                stdin_text = combined
            else:
                stdin_text = None
            try:
                done = subprocess.run(  # noqa: S603 - argv from registered runtime TOML, no shell
                    argv,
                    input=stdin_text,
                    capture_output=True,
                    text=True,
                    cwd=workdir,
                    env=env,
                    timeout=spec.timeout_seconds,
                    check=False,
                )
            except FileNotFoundError as exc:
                raise Unavailable(f"{runtime.binary} is not installed on this machine") from exc
            except subprocess.TimeoutExpired as exc:
                raise Unavailable("side chat timed out waiting for the agent") from exc
            if done.returncode != 0:
                detail = (done.stderr or done.stdout).strip().splitlines()
                reason = detail[-1][:200] if detail else f"exit {done.returncode}"
                raise SideChatCommandFailed(f"side chat failed: {reason}")
            text = ""
            if spec.output == "file" and output_file.exists():
                text = output_file.read_text(encoding="utf-8", errors="replace").strip()
            if not text:
                text = done.stdout.strip()
            if not text:
                raise SideChatCommandFailed("side chat returned an empty reply")
            return text[:MAX_OUTPUT]
