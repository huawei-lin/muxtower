"""What Tailscale's own state says about this daemon, and when `tailscale serve` may be run again for a port."""

import copy
from typing import Any

import pytest

from muxtower.connection.serve_config import UnknownShape, floor, parse, version_of
from tests.connection_fakes import NAME, PORT, TARGET, serving, status

HOST = f"{NAME}:443"


def ports(config: object) -> list[tuple[int, bool, str | None]]:
    return [(p.port, p.funnel, p.alone) for p in parse(status(), config, PORT).ports]


def test_name_addresses_and_ports() -> None:
    state = parse(status(), serving(), PORT)
    assert state.name == NAME and state.addresses == ("100.64.0.10", "fd7a:115c:a1e0::10")
    assert state.daemon_version == (1, 106, 0)
    assert ports(serving()) == [(443, True, TARGET)]
    assert ports(serving(8443, funnel=False)) == [(8443, False, None)]
    assert state.url(443) == f"https://{NAME}" and state.url(8443) == f"https://{NAME}:8443"
    assert ports(None) == [] and ports({}) == []


def test_another_programs_port_is_not_ours() -> None:
    assert ports(serving(proxy="http://127.0.0.1:3000")) == []
    assert ports(serving(proxy="http://192.168.1.20:8731")) == []


def _with(change: Any) -> dict[str, Any]:
    config = copy.deepcopy(serving())
    change(config)
    return config


OTHER = "other-box.tail0000.ts.net:443"
SHARED = {
    "another path": lambda c: c["Web"][HOST]["Handlers"].update({"/app": {"Proxy": "http://127.0.0.1:3000"}}),
    "a handler with more to it": lambda c: c["Web"][HOST]["Handlers"]["/"].update({"AcceptAppCaps": ["x"]}),
    "another hostname": lambda c: c["Web"].update({OTHER: {"Handlers": {"/": {"Proxy": TARGET}}}}),
    "Funnel for another hostname": lambda c: c["AllowFunnel"].update({OTHER: True}),
    "a service": lambda c: c.update({"Services": {"svc:web": {"TCP": {"443": {"HTTPS": True}}}}}),
    "a service's web": lambda c: c.update({"Services": {"svc:web": {"Web": {"web.tail0000.ts.net:443": {}}}}}),
    "a service on every port": lambda c: c.update({"Services": {"svc:web": {"Tun": True}}}),
    "one in a terminal": lambda c: c.update({"Foreground": {"abc": serving()}}),
    "more on the port itself": lambda c: c["TCP"]["443"].update({"ProxyProtocol": 1}),
}


@pytest.mark.parametrize("why", sorted(SHARED))
def test_a_shared_port_is_left_alone(why: str) -> None:
    found = ports(_with(SHARED[why]))
    assert found == [(443, True, None)]


def test_a_service_on_another_port_is_no_reason() -> None:
    config = _with(lambda c: c.update({"Services": {"svc:web": {"TCP": {"8443": {"HTTPS": True}}}}}))
    assert ports(config) == [(443, True, TARGET)]


def test_what_only_steps_can_turn_off() -> None:
    assert ports(serving(9443)) == [(9443, True, None)]  # no port of Funnel's
    assert ports({"Foreground": {"abc": serving()}}) == [(443, True, None)]
    forward = {"TCP": {"443": {"TCPForward": f"127.0.0.1:{PORT}", "TerminateTLS": NAME}}, "AllowFunnel": {HOST: True}}
    assert ports(forward) == [(443, True, None)]
    for proxy in (str(PORT), f"localhost:{PORT}", f"{TARGET}/", f"https://127.0.0.1:{PORT}"):
        assert ports(serving(proxy=proxy)) == [(443, True, None)]  # stored otherwise when served again


def test_the_first_version_that_keeps_each_text() -> None:
    assert floor(TARGET, PORT) == (1, 52, 0)
    assert floor(f"http://localhost:{PORT}", PORT) == (1, 70, 0)
    assert floor(f"http://[::1]:{PORT}", PORT) == (1, 106, 0)
    assert floor("http://127.0.0.1:3000", PORT) is None


def test_versions() -> None:
    assert version_of("1.106.2\n  tailscale commit: 0000\n") == (1, 106, 2)
    assert version_of("1.52.0-t0000") == (1, 52, 0)
    assert version_of("devel") is None and version_of(None) is None and version_of("") is None


@pytest.mark.parametrize(
    "config",
    [[], "x", {"Web": []}, {"Web": {HOST: []}}, {"Web": {"no-port": {}}}, {"TCP": {"443": 1}}, {"Foreground": []}],
)
def test_an_unknown_shape_is_said_so(config: object) -> None:
    with pytest.raises(UnknownShape):
        parse(status(), config, PORT)


@pytest.mark.parametrize("bad", [None, [], {}, {"Self": {}}, {"Self": {"DNSName": ""}}])
def test_an_unknown_status_is_said_so(bad: object) -> None:
    with pytest.raises(UnknownShape):
        parse(bad, {}, PORT)
