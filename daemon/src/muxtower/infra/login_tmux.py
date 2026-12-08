"""Tmux login terminals live on throwaway servers outside all session scanners."""

import os
from pathlib import Path

from muxtower.errors import Conflict, Unavailable
from muxtower.infra.tmux import _ENV, TmuxCli, TmuxError, literal
from muxtower.terminal.ports import PaneRef


class LoginTmux(TmuxCli):
    def start(self, socket: str, home: Path, command: str, env: dict[str, str], unset: tuple[str, ...]) -> PaneRef:
        env_args = [arg for key, value in env.items() for arg in ("-e", literal(f"{key}={value}"))]
        # A daemon launched from an agent's pane can inherit its hook identity.
        unset += ("MUXTOWER_SESSION_ID", "MUXTOWER_HOOK_TOKEN")
        # Only a line-mode login that respects the tty is kept from echoing the pasted code; one in raw mode
        # (the claude CLI) echoes it anyway, and the pane is killed right after.
        command_args = [
            "env", *(arg for name in unset for arg in ("-u", name)), "/bin/sh", "-c",
            'stty -echo && exec /bin/sh -c "$1"', "login", command,
        ]  # fmt: skip
        try:
            result = self._run(
                socket, "-f", "/dev/null", "start-server",
                ";", "set-option", "-g", "history-limit", "1",
                ";", "set-option", "-gw", "remain-on-exit", "on",
                ";", "new-session", "-d", "-c", literal(str(home)), "-x", "120", "-y", "24",
                *env_args, "-P", "-F", "#{pane_id}", "--", *(literal(arg) for arg in command_args),
            )  # fmt: skip
        except TmuxError:
            raise Unavailable("could not start the account login terminal") from None
        pane_id = result.stdout.strip()
        if not pane_id.startswith("%"):
            raise Unavailable("could not start the account login terminal")
        return PaneRef(socket=socket, pane_id=pane_id)

    def running(self, pane: PaneRef) -> bool:
        try:
            shown = self._run(pane.socket, "display-message", "-p", "-t", pane.pane_id, "#{pane_dead}", check=False)
        except TmuxError:
            raise Unavailable("could not inspect the account login terminal") from None
        return shown.returncode == 0 and shown.stdout.strip() == "0"

    def screen(self, pane: PaneRef) -> str:
        try:
            return self.capture(pane) or ""
        except TmuxError:
            raise Unavailable("could not read the account login terminal") from None

    def send(self, pane: PaneRef, code: str) -> None:
        if not self.running(pane):
            raise Conflict("the login command has ended")
        try:
            self._paste_code(pane, code)
        except TmuxError:
            raise Unavailable("could not send the login code") from None

    def _paste_code(self, pane: PaneRef, code: str) -> None:
        try:
            # Keep the code off subprocess argv and remove the buffer even if pasting fails.
            self._run(pane.socket, "load-buffer", "-b", "login-code", "-", stdin=code)
            self._run(
                pane.socket, "paste-buffer", "-d", "-b", "login-code", "-t", pane.pane_id,
                ";", "send-keys", "-t", pane.pane_id, "Enter",
            )  # fmt: skip
        finally:
            try:
                self._run(pane.socket, "delete-buffer", "-b", "login-code", check=False)
            finally:
                self._run(pane.socket, "clear-history", "-t", pane.pane_id, check=False)

    def stop(self, socket: str, pane: PaneRef | None) -> None:
        try:
            try:
                self._run(socket, "clear-history", "-t", pane.pane_id if pane else "0", check=False)
            finally:
                self._run(socket, "kill-server", check=False)
        except TmuxError:
            raise Unavailable("could not clean up the account login terminal") from None
        # tmux leaves its socket file after kill-server: one per attempt, kept forever.
        try:
            socket_path(socket).unlink(missing_ok=True)
        except OSError:
            raise Unavailable("could not clean up the account login terminal") from None


def socket_path(socket: str) -> Path:
    """Where tmux puts `-L socket`: $TMUX_TMPDIR (else /tmp), then tmux-<uid>."""
    if not socket or "/" in socket or socket in (".", ".."):
        raise ValueError("not a socket name")
    return Path(_ENV.get("TMUX_TMPDIR") or "/tmp") / f"tmux-{os.getuid()}" / socket  # noqa: S108 - tmux's own default
