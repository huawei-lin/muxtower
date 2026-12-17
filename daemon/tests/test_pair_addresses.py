"""`muxtower pair` lists only addresses that work, and says what each is good for."""

from typing import Any

import pytest

from muxtower.cli import expose
from muxtower.cli.expose import tailscale_url
from muxtower.cli.pair import candidates


def test_a_daemon_on_this_machine_only_marks_its_lan_address_unreachable() -> None:
    found = dict(candidates(8731, "127.0.0.1", None, "192.168.1.20"))
    assert "this machine only (run `muxtower expose lan`)" in found["http://192.168.1.20:8731"]


def test_a_daemon_on_the_lan_says_a_hosted_app_cannot_use_plain_http() -> None:
    found = dict(candidates(8731, "0.0.0.0", None, "192.168.1.20"))  # noqa: S104 - what the config says
    assert "open it directly in a browser" in found["http://192.168.1.20:8731"]
    assert "cannot pair with plain HTTP" in found["http://192.168.1.20:8731"]


def test_a_tailscale_address_comes_first() -> None:
    found = candidates(8731, "0.0.0.0", "https://nas.tailnet.ts.net", "192.168.1.20")  # noqa: S104
    assert found[0] == ("https://nas.tailnet.ts.net", "Tailscale (https): works from any app, a hosted one too")
    assert [url for url, _ in candidates(8731, "127.0.0.1", None, None)] == ["http://127.0.0.1:8731"]


# --- The Tailscale line: only where `tailscale serve` reaches this daemon --------------------------------------

NAME = "build-box.tail1234.ts.net"


def _tailscale(monkeypatch: pytest.MonkeyPatch, web: dict[str, Any] | None, running: bool = True) -> None:
    status = {"BackendState": "Running" if running else "Stopped", "Self": {"DNSName": f"{NAME}."}}
    answers = {("status",): status, ("serve", "status"): {"Web": web} if web is not None else {}}
    monkeypatch.setattr(expose, "find_tailscale", lambda: "/usr/bin/tailscale")
    monkeypatch.setattr(expose, "_json", lambda _binary, *args: answers.get(args))


def _web(port: str, proxy: str) -> dict[str, Any]:
    return {f"{NAME}:{port}": {"Handlers": {"/": {"Proxy": proxy}}}}


def test_the_tailscale_url_only_where_tailscale_serve_reaches_this_daemon(monkeypatch: pytest.MonkeyPatch) -> None:
    _tailscale(monkeypatch, _web("443", "http://127.0.0.1:8731"))
    assert tailscale_url(8731) == f"https://{NAME}"
    assert tailscale_url(8741) is None  # a second daemon on this machine: not its address
    _tailscale(monkeypatch, {**_web("443", "http://127.0.0.1:8731"), **_web("8443", "http://localhost:8741")})
    assert tailscale_url(8741) == f"https://{NAME}:8443"
    _tailscale(monkeypatch, _web("443", "http://127.0.0.1:3000"))  # another app
    assert tailscale_url(8731) is None
    _tailscale(monkeypatch, _web("443", "http://10.0.0.5:8731"))  # another machine's port
    assert tailscale_url(8731) is None
    _tailscale(monkeypatch, None)  # serving nothing
    assert tailscale_url(8731) is None
    _tailscale(monkeypatch, _web("443", "http://127.0.0.1:8731"), running=False)
    assert tailscale_url(8731) is None
