import socket

import pytest

from muxtower.cli.listeners import listeners
from muxtower.lan import addresses


def test_linux_and_mac_interfaces() -> None:
    assert addresses("""1: eth0: <UP>
    inet 192.168.1.20/24
    inet6 fe80::1/64
    inet 127.0.0.1/8
    inet 169.254.1.1/16
    inet 192.0.2.1/24
2: docker0: <UP>
    inet 172.17.0.1/16
en0: flags
    inet6 fd00::1 prefixlen 64
utun1: flags
    inet6 fd00::2 prefixlen 64
""") == {"192.168.1.20": "eth0", "fd00::1": "en0"}


def test_missing_extra_keeps_primary(monkeypatch: pytest.MonkeyPatch) -> None:
    create = socket.create_server

    def bind(address: tuple[str, int], **kwargs: int) -> socket.socket:
        if address[0] != "127.0.0.1":
            raise OSError("address unavailable")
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
    assert warnings == ["LAN address 192.168.1.20 is gone; run muxtower expose lan"]
