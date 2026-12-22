"""`muxtower setup`: the step runner, the first-start offer, the read-only report for agents and scripts, the phone
connection and pairing steps; on a made-up machine (ada on build-box), nothing on this machine called."""

import argparse
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from muxtower.cli import main as cli_main
from muxtower.cli.setup import STEPS, connection, first_start, offer, pairing, setup
from muxtower.cli.setup.steps import Option, Outcome, Step, choose, clean, pick_steps, run_steps
from muxtower.config import config_path
from tests.setup_fakes import Machine, no_subprocess  # noqa: F401

pytestmark = pytest.mark.usefixtures("no_subprocess")


def step(key: str, ok: bool = True, seen: list[str] | None = None) -> Step:
    def apply(ctx: Any, option: Option) -> Outcome:
        (seen if seen is not None else []).append(f"{key}:{option.key}")
        return Outcome(ok, [] if ok else [f"{key} failed"])

    return Step(key, key.title(), "Which?", lambda _: f"{key} now",
                lambda _: [Option("a", "First"), Option("b", "Second")], apply)  # fmt: skip


# --- the runner -----------------------------------------------------------------------------------------------


def test_choose_takes_the_first_on_enter_or_end_of_input_and_asks_again_on_a_wrong_answer(tmp_path: Path) -> None:
    options = [Option("a", "First"), Option("b", "Second")]
    assert choose(Machine(tmp_path, answers=[""]).context(), options, "?").key == "a"
    assert choose(Machine(tmp_path / "2", answers=[]).context(), options, "?").key == "a"
    machine = Machine(tmp_path / "3", answers=["9", "x", "2"])
    assert choose(machine.context(), options, "?").key == "b" and len(machine.asked) == 3
    assert choose(Machine(tmp_path / "4", answers=["9", "9", "9", "2"]).context(), options, "?").key == "a"


def test_a_failed_step_is_said_and_the_next_one_runs(tmp_path: Path) -> None:
    seen: list[str] = []
    machine = Machine(tmp_path, answers=["2", ""])
    done = run_steps(machine.context(), [step("one", ok=False, seen=seen), step("two", seen=seen)])
    assert seen == ["one:b", "two:a"] and [o.ok for _, o in done] == [False, True]
    assert "one failed" in machine.said and "  One: one now (not done, see above)" in machine.said


def test_on_a_machine_set_up_before_only_the_picked_steps_run(tmp_path: Path) -> None:
    steps = [step("one"), step("two"), step("three")]
    assert pick_steps(Machine(tmp_path, answers=["3, 1 9 x 3"]).context(), steps) == [steps[0], steps[2]]
    assert pick_steps(Machine(tmp_path / "2", answers=[""]).context(), steps) == []


def test_text_from_the_daemon_loses_escape_sequences_and_format_characters() -> None:
    assert clean("phone\x1b]0;owned\x07\u202e\x9b2J") == "phone]0;owned2J"


# --- first start ----------------------------------------------------------------------------------------------


def offer_case(tmp_path: Path, **changes: Any) -> bool:
    machine = Machine(tmp_path)
    env = {k: v for k, v in changes.pop("env", {}).items()}
    tty = changes.pop("tty", True)
    if changes.pop("config", False):
        machine.config.parent.mkdir(parents=True)
        machine.config.write_text("")
    for name in changes.pop("files", ()):
        machine.state.mkdir(parents=True, exist_ok=True)
        (machine.state / name).write_text("x")
    machine.daemon.up = changes.pop("running", False)
    return first_start.should_offer(env, tty, changes.pop("inside", False), machine.settings(), machine.config,
                                    machine.daemon.running)  # fmt: skip


@pytest.mark.parametrize(
    ("case", "offered"),
    [
        ({}, True),
        ({"tty": False}, False),
        ({"config": True}, False),
        ({"files": ["pairing-latch"]}, False),
        ({"files": ["setup-done"]}, False),
        ({"running": True}, False),
        ({"inside": True}, False),
        ({"env": {"MUXTOWER_MCP_TOKEN": "made-up"}}, False),
        ({"env": {"MUXTOWER_NO_SETUP": "1"}}, False),
    ],
)
def test_setup_is_offered_only_at_a_terminal_on_a_machine_with_nothing_set_up(
    tmp_path: Path, case: dict[str, Any], offered: bool
) -> None:
    assert offer_case(tmp_path, **case) is offered


def first(machine: Machine) -> None:
    machine.env["MUXTOWER_CONFIG"] = str(machine.config)  # where `config_path` looks
    offer(machine.context(), True, with_pair=True)


def test_no_is_remembered_in_a_private_file_and_never_asked_again(tmp_path: Path) -> None:
    machine = Machine(tmp_path, answers=["n"])
    first(machine)
    marker = machine.state / first_start.MARKER
    assert marker.read_text().startswith("declined 2026-03-04") and stat.S_IMODE(marker.stat().st_mode) == 0o600
    machine.answers = ["y"]
    first(machine)
    assert len(machine.asked) == 1


def test_no_answer_writes_nothing_and_asks_again_next_time(tmp_path: Path) -> None:
    machine = Machine(tmp_path, answers=[])
    first(machine)
    assert not (machine.state / first_start.MARKER).exists() and len(machine.asked) == 1


def test_yes_walks_every_step_with_its_defaults_and_marks_it_finished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pairing, "cmd_pair", lambda args, daemon: 0)
    machine = Machine(tmp_path, answers=["y"])  # then Enter (end of input) everywhere: the defaults
    machine.system.binaries = {"tmux", "claude", "codex"}
    first(machine)
    text = machine.text()
    assert "== Checks ==" in text and "agents found: claude, codex" in text
    assert "== Background service ==" in text and "== Phone connection ==" in text and "== Pair a phone ==" in text
    assert (machine.state / first_start.MARKER).read_text().startswith("finished")
    assert not machine.config.exists()  # Later, the default: nothing exposed


def test_only_the_commands_a_person_starts_muxtower_with_offer_it() -> None:
    def args(command: str | None, **flags: Any) -> argparse.Namespace:
        return argparse.Namespace(command=command, join=None, leave=False, revoke=None, **flags)

    assert cli_main._offers_setup(args(None)) and cli_main._offers_setup(args("run"))
    assert cli_main._offers_setup(args("pair"))
    for command in ("serve", "trigger", "expose", "attach", "setup"):
        assert not cli_main._offers_setup(args(command))
    assert not cli_main._offers_setup(argparse.Namespace(command="pair", join="https://hub.example", leave=False,
                                                         revoke=None))  # fmt: skip
    assert config_path({"MUXTOWER_CONFIG": "/home/ada/x.toml"}) == Path("/home/ada/x.toml")


# --- muxtower setup without a terminal or in an agent's shell -------------------------------------------------


@pytest.mark.parametrize("who", ["script", "claude", "session"])
def test_setup_only_reports_without_a_terminal_and_in_an_agents_shell(tmp_path: Path, who: str) -> None:
    machine = Machine(tmp_path, answers=["1", "1", "1"])
    machine.inside_claude = who == "claude"
    if who == "session":
        machine.env["MUXTOWER_MCP_TOKEN"] = "made-up-token"
    assert setup(machine.context(), tty=who != "script") == 0
    assert machine.asked == [] and not machine.state.exists() and not machine.config.exists()
    changing = [c for c in machine.system.calls if c[2] not in ("show-environment", "is-enabled", "is-active")
                and c[1] != "show-user"]  # fmt: skip
    assert changing == []
    assert ("own terminal" if who != "script" else "in a terminal") in machine.text()
    assert "1. Checks:" in machine.text() and "4. Pair a phone:" in machine.text()


def test_setup_run_again_changes_only_what_is_picked(tmp_path: Path) -> None:
    machine = Machine(tmp_path, answers=[""])
    first_start.mark(machine.state, "finished", datetime(2026, 1, 2, tzinfo=UTC))
    setup(machine.context(), tty=True)
    assert "Change which?" in machine.asked[-1] and "==" not in machine.text()
    assert [s.key for s in STEPS] == ["check", "service", "connection", "pair"]


# --- phone connection -----------------------------------------------------------------------------------------


class Exposed:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, machine: Machine) -> None:
        self.calls: list[tuple[str, argparse.Namespace, dict[str, Any]]] = []
        self.machine = machine

        def lan(args: argparse.Namespace, daemon: Any, **kw: Any) -> int:
            self.calls.append(("lan", args, kw))
            if not args.off:
                machine.config.parent.mkdir(parents=True, exist_ok=True)
                machine.config.write_text('lan = "approved"\nlan_networks = ["10.0.0.0/24 via none"]\n')
            return 0

        def expose(args: argparse.Namespace, daemon: Any) -> int:
            self.calls.append(("tailscale", args, {}))
            return 0

        monkeypatch.setattr(connection, "cmd_lan", lan)
        monkeypatch.setattr(connection, "cmd_expose", expose)


def test_connection_offers_later_first_on_a_fresh_machine_and_says_what_each_means(tmp_path: Path) -> None:
    ctx = Machine(tmp_path).context()
    options = connection.options(ctx)
    assert [o.key for o in options] == ["later", "lan", "tailscale", "both"]
    assert "NOT encrypted" in options[1].detail and "encrypted" in options[2].detail
    assert "not installed here" in options[2].detail
    assert connection.current(ctx) == "this machine only"


def test_lan_runs_expose_lan_with_its_question(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine = Machine(tmp_path, answers=["2"])
    exposed = Exposed(monkeypatch, machine)
    from muxtower.cli.setup.steps import run_step

    run_step(machine.context(), connection.CONNECTION)
    kind, args, kw = exposed.calls[0]
    assert (
        kind == "lan"
        and not (args.approved or args.any_private or args.this_range or args.off)
        and kw["interactive"] is True
    )
    ctx = machine.context()
    ctx.reload()
    assert connection.current(ctx) == "LAN: approved networks (1)"
    assert [o.key for o in connection.options(ctx)] == ["keep", "tailscale", "lan_off"]


def test_keep_changes_nothing_and_off_is_its_own_option(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine = Machine(tmp_path)
    machine.config.parent.mkdir(parents=True)
    machine.config.write_text('public_url = "https://build-box.example-tailnet.ts.net"\n')
    exposed = Exposed(monkeypatch, machine)
    ctx = machine.context()
    ctx.reload()
    before = machine.config.read_bytes()
    assert connection.apply(ctx, Option("keep", "Keep")).ok and exposed.calls == []
    assert machine.config.read_bytes() == before
    assert connection.current(ctx) == "Tailscale: https://build-box.example-tailnet.ts.net"
    connection.apply(ctx, Option("tailscale_off", "Turn Tailscale off"))
    assert exposed.calls[0][0] == "tailscale" and exposed.calls[0][1].off is True


# --- pairing --------------------------------------------------------------------------------------------------


def paired(machine: Machine, monkeypatch: pytest.MonkeyPatch, devices: list[list[dict[str, str]]]) -> None:
    lists = iter(devices)
    last: list[list[dict[str, str]]] = [[]]

    def listed() -> list[dict[str, str]]:
        last[0] = next(lists, last[0])
        return last[0]

    machine.daemon.replies["GET /v1/devices"] = listed
    monkeypatch.setattr(pairing, "cmd_pair", lambda args, daemon: 0)


def test_pairing_waits_for_a_device_made_after_the_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine = Machine(tmp_path, answers=[""])
    old = {"name": "Old tablet", "created_at": "2026-01-01T00:00:00+00:00"}
    other = {"name": "Paired another way", "created_at": "2026-03-04T05:06:00+00:00"}  # before the code
    new = {"name": "Ada's phone\x1b[2J", "created_at": "2026-03-04T05:06:30+00:00"}
    paired(machine, monkeypatch, [[old], [old, other], [old, other], [old, other, new]])
    outcome = pairing.apply(machine.context(now=lambda: datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)),
                            Option("pair", "Show"))  # fmt: skip
    assert machine.daemon.started == 1
    assert outcome.ok and outcome.lines == ["Paired: Ada's phone[2J"]


def test_pairing_stops_waiting_when_the_code_expires(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    machine = Machine(tmp_path)
    paired(machine, monkeypatch, [[]])
    outcome = pairing.apply(machine.context(), Option("pair", "Show"))
    assert not outcome.ok and "expired" in outcome.lines[0] and machine.ticks >= 300


def test_a_node_of_a_hub_defaults_to_pairing_on_the_hub(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    machine.daemon.up = True
    machine.daemon.replies["GET /v1/hub"] = {"url": "https://hub.example\x1b]0;x\x07"}
    ctx = machine.context()
    options = pairing.options(ctx)
    assert options[0].key == "later" and "https://hub.example]0;x" in options[0].detail
    assert pairing.current(ctx) == "0 devices paired; this machine reports to the hub https://hub.example]0;x"


def test_no_agent_found_names_what_the_runtime_files_look_for(tmp_path: Path) -> None:
    from muxtower.cli.setup import check
    from muxtower.runtimes.spec import load_runtimes

    machine = Machine(tmp_path)
    machine.system.binaries = {"tmux"}
    said = check.current(machine.context())
    binaries = {rt.config.binary for rt in load_runtimes(machine.settings().config_dir / "runtimes").values()}
    assert "no agent found (looked for: " in said and all(b in said for b in binaries)


@pytest.mark.parametrize("cheap", ["no_tty", "opt_out", "agent", "set_up"])
def test_the_offer_reads_nothing_about_the_install_until_it_could_happen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cheap: str
) -> None:
    import muxtower.cli.setup as setup_module

    machine = Machine(tmp_path)
    monkeypatch.delenv("MUXTOWER_NO_SETUP", raising=False)
    monkeypatch.delenv("MUXTOWER_MCP_TOKEN", raising=False)
    monkeypatch.setenv("MUXTOWER_CONFIG", str(machine.config))
    monkeypatch.setattr(setup_module, "_tty", lambda: cheap != "no_tty")
    monkeypatch.setattr(setup_module, "STARTED_INSIDE_CLAUDE", False)
    if cheap == "opt_out":
        monkeypatch.setenv("MUXTOWER_NO_SETUP", "1")
    elif cheap == "agent":
        monkeypatch.setenv("MUXTOWER_MCP_TOKEN", "made-up-token")
    elif cheap == "set_up":
        machine.config.parent.mkdir(parents=True)
        machine.config.write_text("")

    def refuse(_: object) -> None:
        raise AssertionError("the context was built")

    monkeypatch.setattr(setup_module, "real_context", refuse)
    setup_module.offer_first(machine.daemon, with_pair=True)


@pytest.mark.parametrize(
    ("url", "tailnet"),
    [
        ("https://build-box.example-tailnet.ts.net", True),
        ("https://build-box.example-tailnet.ts.net:8443/", True),
        ("http://build-box.example-tailnet.ts.net", False),
        ("https://muxtower.example.com/?next=x.ts.net", False),
        ("https://ts.net.example.com", False),
        (None, False),
    ],
)
def test_a_tailnet_address_is_https_on_a_ts_net_name(url: str | None, tailnet: bool) -> None:
    from muxtower.cli.expose import is_tailnet_url

    assert is_tailnet_url(url) is tailnet
