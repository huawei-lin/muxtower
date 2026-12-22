"""Whether the sign-in a session runs with changed: by its login file's size and times, never by what it holds."""

import sys
import time
from pathlib import Path

from muxtower.agents.accounts import Accounts
from muxtower.agents.home import agent_home
from muxtower.agents.logins.ports import LoginAdapter, LoginStatus
from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.sessions.ports import SessionRecord


class SignIns:
    def __init__(self, accounts: Accounts) -> None:
        self.accounts = accounts

    def _where(self, record: SessionRecord) -> tuple[LoginAdapter, Path] | None:
        spec = self.accounts.spec(record.runtime)
        adapter = LOGIN_ADAPTERS.get(spec.login_check or "") if spec else None
        if spec is None or adapter is None or adapter.file is None or sys.platform in adapter.unsupported_platforms:
            return None
        root = record.account.root if record.account else record.launch_home
        root = root or agent_home(spec, self.accounts.home, self.accounts.env)
        return (adapter, Path(root)) if root else None

    def marker(self, record: SessionRecord) -> tuple[int, ...] | None:
        """Differs once the file was written again; None where no file is known to hold it. No file: ()."""
        if (where := self._where(record)) is None:
            return None
        adapter, root = where
        try:
            stat = (root / str(adapter.file)).stat()
        except OSError:
            return ()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino

    def present(self, record: SessionRecord) -> bool:
        where = self._where(record)
        return where is not None and where[0].check(where[1], time.time()) is LoginStatus.PRESENT
