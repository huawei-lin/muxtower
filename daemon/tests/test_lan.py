import argparse
import errno
import socket
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from muxtower.cli.listeners import listeners
from muxtower.lan import ALL_IPV4, addresses, menu_addresses


def test_linux_and_mac_interfaces() -> None:
    assigned = addresses("""1: eth0: <UP>
    inet 192.168.1.20/24
    inet6 fe80::1/64
    inet 127.0.0.1/8
    inet 169.254.1.1/16
    inet 192.0.2.1/24
2: docker0: <UP>
    inet 172.17.0.1/16
3: br0: <UP>
    inet 10.0.0.1/24
4: br-example: <UP>
    inet 10.0.0.2/24
bridge0: flags
    inet 10.0.0.3 netmask 0xffffff00
en0: flags
    inet6 fd00::1 prefixlen 64
utun1: flags
    inet6 fd00::2 prefixlen 64
""")
    assert len(assigned) == 7
    assert menu_addresses(assigned) == {"192.168.1.20": "eth0", "fd00::1": "en0", "10.0.0.1": "br0"}


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        (
            errno.EADDRNOTAVAIL,
            "LAN address 192.168.1.20 was not available at start: restart muxtower once the network is up, "
            "or run muxtower expose lan if it changed",
        ),
        (errno.EADDRINUSE, "Port 0 is in use by another program on 192.168.1.20."),
        (errno.EACCES, "Cannot listen on LAN address 192.168.1.20: permission denied"),
    ],
)
def test_missing_extra_keeps_primary(monkeypatch: pytest.MonkeyPatch, number: int, expected: str) -> None:
    create = socket.create_server

    def bind(address: tuple[str, int], **kwargs: int) -> socket.socket:
        if address[0] != "127.0.0.1":
            raise OSError(number, "permission denied")
        return create(address, **kwargs)

    monkeypatch.setattr(socket, "create_server", bind)
    warnings: list[str] = []
    with listeners("127.0.0.1", 0, ["192.168.1.20"], warnings) as sockets:
        (primary,) = sockets
        assert not primary.get_inheritable()
        assert primary.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR)
        with socket.create_connection(primary.getsockname(), timeout=2), primary.accept()[0] as peer:
            assert peer.getpeername()[0] == "127.0.0.1"
        with pytest.raises(OSError), listeners("127.0.0.1", primary.getsockname()[1], [], []):
            pytest.fail("primary bind failure ignored")
    assert primary.fileno() == -1
    assert warnings == [expected]


def test_wildcard_checks_primary_then_uses_one_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    probe, wildcard = MagicMock(), MagicMock()
    wildcard.__enter__.return_value = wildcard
    create = MagicMock(side_effect=[probe, wildcard])
    monkeypatch.setattr(socket, "create_server", create)
    with listeners("127.0.0.1", 8749, [ALL_IPV4, "192.168.1.20"], []) as sockets:
        probe.close.assert_called_once()
        assert sockets == [wildcard]
        assert [call.args[0][0] for call in create.call_args_list] == ["127.0.0.1", ALL_IPV4]


def test_wildcard_cannot_hide_primary_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    create = MagicMock(side_effect=OSError(errno.EADDRINUSE, "port taken"))
    monkeypatch.setattr(socket, "create_server", create)
    with pytest.raises(OSError, match="port taken"), listeners("127.0.0.1", 8749, [ALL_IPV4], []):
        pytest.fail("primary bind failure ignored")
    assert [call.args[0][0] for call in create.call_args_list] == ["127.0.0.1"]


def test_serve_reports_primary_conflict_without_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from muxtower.cli import serve
    from muxtower.config import load_settings

    settings = load_settings(
        config_file=tmp_path / "none.toml",
        env={},
        overrides={
            "state_dir": tmp_path / "state",
            "port": 8749,
            "extra_hosts": [ALL_IPV4],
            "public_url": "https://hub.example",
        },
    )
    monkeypatch.setattr(serve, "_settings", lambda _: settings)
    monkeypatch.setattr(serve, "inside_claude_code", lambda _: None)
    monkeypatch.setattr(serve, "redact_logs", lambda: None)
    monkeypatch.setattr(serve, "TmuxCli", MagicMock())
    monkeypatch.setattr(serve, "create_app", MagicMock())
    monkeypatch.setattr(serve.uvicorn, "Config", MagicMock())
    monkeypatch.setattr(serve.uvicorn, "Server", MagicMock())
    monkeypatch.delenv(serve.RESTARTED_ENV, raising=False)
    monkeypatch.setattr(socket, "create_server", MagicMock(side_effect=OSError(errno.EADDRINUSE, "port taken")))
    assert serve.cmd_serve(argparse.Namespace()) == 1
    lines = capsys.readouterr().err.splitlines()
    assert "plain HTTP" in lines[0]
    assert "Cannot listen on 127.0.0.1 port 8749:" in lines[-1] and "port taken" in lines[-1]
