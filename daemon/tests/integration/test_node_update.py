"""A node keeps to its hub's version (`nodes/update.py`): over a real link, with the install from PyPI
and the restart faked."""

import logging
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower import __version__
from muxtower.app import create_app
from muxtower.nodes.protocol import OLDEST, PROTOCOL, Hello, agree
from muxtower.nodes.update import NOT_YET_SECONDS, RETRY_SECONDS, Policy, Updater, newer, not_on_index
from tests.fakes import FakeTmux
from tests.integration.test_node_link import Running, _free_port, _settings, _until, hub  # noqa: F401 - a fixture


def _node(
    tmp_path: Path, policy: Policy, protocol: int, oldest: int | None = None
) -> tuple[FastAPI, list[list[str]], threading.Event]:
    node = create_app(_settings(tmp_path, "mac", _free_port()), tmux=FakeTmux(), run_loops=False)
    client = node.state.hub
    client.hello = lambda: Hello(protocol=protocol, oldest=oldest, name="mac", version="0.0.9")
    updater = client.updater
    updater.policy, updater.version, updater.source = policy, "0.0.9", False
    ran: list[list[str]] = []
    restarted = threading.Event()

    def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        ran.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    updater.run, updater.restart = run, restarted.set
    return node, ran, restarted


def _join(hub_app: FastAPI, hub_url: str, node: FastAPI) -> None:
    node.state.hub.join(hub_url, hub_app.state.pairing.create_code("phone").code)


def test_a_node_the_hub_refuses_installs_the_hub_s_version(hub: tuple[FastAPI, str], tmp_path: Path) -> None:  # noqa: F811
    hub_app, hub_url = hub
    node, ran, restarted = _node(tmp_path, "incompatible", PROTOCOL + 1)
    link = Running(node.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node)
        assert restarted.wait(10)
        assert ran[0][-1] == f"muxtower=={__version__}"
        assert _until(lambda: node.state.hub.status().error) == (
            f"the hub runs muxtower {__version__}: run `pipx install --force muxtower=={__version__}` here"
        )  # had it not restarted
    finally:
        link.stop()


def test_an_older_node_is_told_and_follows_only_when_it_always_does(
    hub: tuple[FastAPI, str],  # noqa: F811
    tmp_path: Path,
) -> None:
    hub_app, hub_url = hub
    node, ran, _ = _node(tmp_path, "incompatible", PROTOCOL)
    link = Running(node.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node)
        status = _until(lambda: (s := node.state.hub.status()).connected and s.hub_version and s)
        assert status.update == __version__ and ran == []
        assert [(n.version, n.update) for n in hub_app.state.nodes.infos()] == [("0.0.9", __version__)]
    finally:
        link.stop()

    always, ran, restarted = _node(tmp_path / "always", "always", PROTOCOL)
    link = Running(always.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, always)
        assert restarted.wait(10) and ran[0][-1] == f"muxtower=={__version__}"
    finally:
        link.stop()


def test_a_newer_node_that_still_speaks_the_hub_s_protocol_links(
    hub: tuple[FastAPI, str],  # noqa: F811
    tmp_path: Path,
) -> None:
    hub_app, hub_url = hub
    node, ran, _ = _node(tmp_path, "incompatible", PROTOCOL + 1, oldest=PROTOCOL)
    link = Running(node.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node)
        assert _until(lambda: node.state.hub.status().connected)
        assert ran == [] and node.state.hub.status().error is None
    finally:
        link.stop()


def test_a_link_speaks_the_older_side_s_protocol_while_both_still_speak_it() -> None:
    assert agree(PROTOCOL, None) == PROTOCOL
    assert agree(PROTOCOL + 1, PROTOCOL) == PROTOCOL  # a newer node talks down
    assert agree(PROTOCOL + 1, None) is None  # one that no longer speaks this hub's protocol
    assert agree(OLDEST, None) == OLDEST  # an older node, in a protocol this hub still speaks
    assert agree(OLDEST - 1, None) is None  # older than this hub still speaks


def test_versions_compare_as_releases() -> None:
    assert newer("0.1.0", "0.1.0.dev0") and newer("0.10.0", "0.9.9") and newer("1.0.0rc1", "1.0.0b2")
    assert not newer("1.0", "1.0.0") and not newer("0.1.0", "0.2.0")
    assert not newer("main", "0.1.0") and not newer("0.1.0", None)


def test_a_failed_install_is_tried_again_later() -> None:  # any failure but "not on the index yet"
    updater, now = Updater("always", version="0.1.0"), [0.0]
    updater.source, updater.clock = False, lambda: now[0]
    updater.run = lambda command, **_: subprocess.CompletedProcess(command, 1, "", "ERROR: disk full")
    assert updater.heard({"version": "0.1.1"}) == "0.1.1"
    updater.install("0.1.1")
    assert updater.heard() is None
    now[0] += RETRY_SECONDS
    assert updater.heard() == "0.1.1"


# What pip (and pipx, which passes it on) and uv say when the index does not list the version yet.
PIP_NOT_YET = (
    "ERROR: Could not find a version that satisfies the requirement muxtower==0.1.339 (from versions: 0.1.337, "
    "0.1.338)\nERROR: No matching distribution found for muxtower==0.1.339\n"
)
UV_NOT_YET = "  × No solution found when resolving dependencies:\n  ╰─▶ Because there is no version of muxtower==0.1.339 and you require muxtower==0.1.339, we can conclude that your requirements are unsatisfiable.\n"  # noqa: E501


def test_not_on_the_index_is_told_from_pip_s_and_uv_s_words_alone() -> None:
    assert not_on_index(PIP_NOT_YET, "0.1.339") and not_on_index(UV_NOT_YET, "0.1.339")
    assert not not_on_index(PIP_NOT_YET, "0.1.33")  # another version's
    assert not not_on_index(PIP_NOT_YET, "0.1.3")
    assert not_on_index("No matching distribution found for muxtower==0.1.34 ", "0.1.34")
    assert not not_on_index("No matching distribution found for muxtower==0.1.341", "0.1.34")  # a longer one
    assert not not_on_index("No matching distribution found for muxtower==0.1.34.post1", "0.1.34")
    assert not not_on_index("No matching distribution found for muxtower==0.1.34rc1", "0.1.34")
    assert not_on_index(PIP_NOT_YET.upper(), "0.1.339")  # case-folded
    assert not not_on_index("ERROR: No matching distribution found for pydantic>=9", "0.1.339")  # a dependency's
    assert not not_on_index("ERROR: Could not install packages due to an OSError", "0.1.339")


def test_a_release_not_on_the_index_yet_is_tried_again_at_1_2_and_4_minutes_then_every_10(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """0.1.338 and 0.1.339: a node told at once failed on an index that did not list the release yet, then
    waited 10 minutes."""
    updater, now, tries = Updater("always", version="0.1.338"), [0.0], []
    updater.source, updater.clock = False, lambda: now[0]

    def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        tries.append(now[0])
        return subprocess.CompletedProcess(command, 1, "", PIP_NOT_YET)

    updater.run = run
    assert updater.heard({"version": "0.1.339"}) == "0.1.339"
    with caplog.at_level(logging.INFO, logger="muxtower.update"):
        for _ in range(6):
            while (target := updater.heard()) is None:
                now[0] += 1.0
            assert target == "0.1.339"
            assert updater.retry_after("0.1.339") >= 60.0 or not tries  # never sooner than a minute
            updater.install(target)
    gaps = [b - a for a, b in zip(tries, tries[1:], strict=False)]
    assert gaps == [*NOT_YET_SECONDS, RETRY_SECONDS, RETRY_SECONDS]
    assert "not on the index yet (just released?): retry 1 of 3 in 1 min" in caplog.text
    assert "retry 3 of 3 in 4 min" in caplog.text and "trying again every 10 min" in caplog.text
    assert "installing muxtower 0.1.339, the hub's version (retry 2 of 3: not on the index before)" in caplog.text


def test_another_failure_after_not_on_the_index_goes_back_to_every_10_minutes() -> None:
    updater, now, said = Updater("always", version="0.1.338"), [0.0], [PIP_NOT_YET]
    updater.source, updater.clock = False, lambda: now[0]
    updater.run = lambda command, **_: subprocess.CompletedProcess(command, 1, "", said[0])
    updater.heard({"version": "0.1.339"})
    updater.install("0.1.339")
    assert updater.retry_after("0.1.339") == NOT_YET_SECONDS[0]
    said[0] = "ERROR: THESE PACKAGES DO NOT MATCH THE HASHES"
    now[0] += NOT_YET_SECONDS[0]
    updater.install("0.1.339")
    assert updater.retry_after("0.1.339") == RETRY_SECONDS
    now[0] += NOT_YET_SECONDS[1]
    assert updater.heard() is None
