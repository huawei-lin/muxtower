"""Benchmark: a whole hub at work, all of it made up. A throwaway daemon (its own port, state, home and tmux server,
nothing of this machine's), 29 panes (23 "claude", 8 of them going to work and back, and 6 "codex"), 550 archived
sessions, 512 Remote Control ids, and stream clients that read the session list.

    poetry run python -m tests.bench_hub [seconds] [--src DIR] [--changes]

`--src`: another checkout's `daemon/src`, to compare with, measured by this same file. `--changes`: the clients take
what changed in the list instead of whole ones. Prints what the daemon used, how
long each list frame held the event loop, how late the loop was, and how many frames equalled the one before. Takes a
minute and a half; not collected by pytest. It ends its own processes and removes its folder, however it ends."""

# ruff: noqa: S603 - fixed commands, over what it made itself

import argparse
import asyncio
import json
import os
import random
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

CLAUDE, WORKING, CODEX, ARCHIVED, REMOTE_IDS, CLIENTS = 23, 8, 6, 550, 512, 2
WARM_UP = 20.0
AGENT = """exec 9<> <(:)
i=0
while :; do
  if [ "$WORKS" = 1 ] && [ $(( (i + OFFSET) % 16 )) -lt 9 ]; then
    printf '\\033[H\\033[2Jstep %s\\n' "$i"; cat "$SCREENS/busy"
  elif [ "$WORKS" = 1 ] || [ $i = 0 ]; then
    printf '\\033[H\\033[2J'; cat "$SCREENS/idle"
  fi
  i=$((i + 1)); read -r -t 0.75 -u 9
done
"""


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(int(len(ordered) * share), len(ordered) - 1)] if ordered else 0.0


# --- the daemon's side: the same daemon, with a clock on what holds its event loop ---------------------------------


def daemon(report: Path) -> None:
    from websockets.extensions import permessage_deflate

    from muxtower.cli.main import main as muxtower
    from muxtower.terminal import stream

    held: dict[str, list[float]] = {"json": [], "deflate": [], "late": []}
    dump, encode = stream.SessionsFrame.model_dump_json, permessage_deflate.PerMessageDeflate.encode

    def timed_dump(self: Any, **kwargs: Any) -> str:
        began = time.perf_counter()
        made = dump(self, **kwargs)
        held["json"].append(time.perf_counter() - began)
        return made

    def timed_encode(self: Any, frame: Any, **kwargs: Any) -> Any:
        lists, began = bytes(frame.data[:17]) == b'{"type":"sessions', time.perf_counter()
        made = encode(self, frame, **kwargs)
        if lists:
            held["deflate"].append(time.perf_counter() - began)
        return made

    async def lateness() -> None:
        while True:
            began = time.perf_counter()
            await asyncio.sleep(0.01)
            held["late"].append(time.perf_counter() - began - 0.01)

    stream.SessionsFrame.model_dump_json = timed_dump  # type: ignore[method-assign,assignment]
    permessage_deflate.PerMessageDeflate.encode = timed_encode  # type: ignore[method-assign]
    from muxtower.sessions.monitor import Monitor

    loop_of, tasks = Monitor.run_loop, []

    async def run_loop(self: Any, *args: Any) -> None:
        asyncio.get_running_loop().add_signal_handler(signal.SIGUSR1, lambda: [v.clear() for v in held.values()])
        asyncio.get_running_loop().add_signal_handler(
            signal.SIGUSR2, lambda: report.write_text(json.dumps({**held, "ticks": [t.seconds for t in self.timings]}))
        )
        tasks.append(asyncio.create_task(lateness()))
        await loop_of(self, *args)

    Monitor.run_loop = run_loop  # type: ignore[method-assign]
    sys.argv = ["muxtower", "serve"]
    sys.exit(muxtower())


# --- what is made up -----------------------------------------------------------------------------------------------


def seed(root: Path, env: dict[str, str]) -> str:
    """The daemon's database as a hub's that has run a while; returns a device token."""
    from muxtower.app import create_app
    from muxtower.config import load_settings
    from muxtower.sessions.models import CreateSession
    from muxtower.sessions.ports import ArchiveRecord, SessionSource
    from tests.fakes import FakeTmux
    from tests.test_linked_archive import make_db

    os.environ.update({k: v for k, v in env.items() if k in ("HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME")})
    claude = Path(env["CLAUDE_CONFIG_DIR"])
    (claude / "sessions").mkdir(parents=True)
    store = Path(env["HOME"]) / ".local" / "share" / "opencode"
    store.mkdir(parents=True)
    make_db(store / "opencode.db")
    work = [root / "work" / f"app-{i}" for i in range(40)]
    for folder in work:
        folder.mkdir(parents=True)
    settings = load_settings(root / "none.toml", env, {"config_dir": root / "config"})
    app = create_app(settings, tmux=FakeTmux(), run_loops=False)
    made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(work[0]), name="a session"))
    view = app.state.directory.get(made.id)
    app.state.sessions.repo.delete(made.id)
    records, now = app.state.archiver.archive_store.repo, datetime.now(UTC)
    chance = random.Random(1)  # noqa: S311 - the same words each run, as hard to compress as people's
    words = ["".join(chance.choices("aeioustrnlmdcp", k=chance.randint(2, 9))) for _ in range(4000)]
    for i in range(ARCHIVED):
        agent, sid = str(uuid.UUID(int=i + 1)), f"{i:012x}"
        folder, runtime, node, transcript = work[i % 40], "claude-code", None, None
        if i % 20 < 8:  # ran on another machine
            node, sid = "mac", f"mac~{sid}"
        elif i % 20 < 10:
            runtime, transcript = "codex", root / "rollouts" / f"rollout-1-{agent}.jsonl"
        elif i % 100 == 99:
            runtime, transcript = "opencode", f"{store / 'opencode.db'}#ses_a"
        else:
            transcript = claude / "projects" / f"-work-app-{i % 150}" / f"{agent}.jsonl"
        if isinstance(transcript, Path):
            transcript.parent.mkdir(parents=True, exist_ok=True)
            transcript.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "Hi"}}) + "\n")
        was = view.model_copy(
            update={"id": sid, "name": f"task {i}", "runtime": runtime, "node": node, "cwd": str(folder),
                    "last_message": " ".join(chance.choices(words, k=180)), "source": SessionSource.LAUNCHED}
        )  # fmt: skip
        kept = json.dumps({"agent_id": agent}) if node is None else None
        at = now - timedelta(minutes=i)
        records.add(
            ArchiveRecord(sid, None, was.model_dump_json(), str(transcript) if transcript else None, None, at, kept)
        )
    for i in range(REMOTE_IDS):
        app.state.sessions.repo.note_remote_ids(f"{i % ARCHIVED:012x}", [f"cse_bench{i:04d}"])
    for p in range(400):  # process files left by processes that are gone
        info = {"pid": 4_100_000 + p, "sessionId": str(uuid.UUID(int=p + 1)), "cwd": str(work[p % 40]),
                "bridgeSessionId": f"session_bench{p:04d}", "procStart": "1"}  # fmt: skip
        (claude / "sessions" / f"{4_100_000 + p}.json").write_text(json.dumps(info))
    _, token = app.state.tokens.create("bench")
    old = time.time_ns() - 3600 * 10**9
    for path in [claude, *claude.rglob("*"), *store.rglob("*")]:
        os.utime(path, ns=(old, old))
    return str(token)


def panes(root: Path, tmux: list[str], env: dict[str, str]) -> None:
    from tests import screens

    (root / "bin").mkdir()
    (root / "screens").mkdir()
    (root / "agent.sh").write_text(AGENT)
    for name in ("claude", "codex"):
        shutil.copy("/bin/bash", root / "bin" / name)  # tmux names a pane's command by its file
    for name, (busy, idle) in {
        "claude": (screens.BUSY, screens.IDLE),
        "codex": (screens.CODEX_WORKING, screens.CODEX_IDLE),
    }.items():
        (root / "screens" / name).mkdir()
        (root / "screens" / name / "busy").write_text(busy)
        (root / "screens" / name / "idle").write_text(idle)
    for i in range(CLAUDE + CODEX):
        name = "claude" if i < CLAUDE else "codex"
        given = {"WORKS": int(i < WORKING), "OFFSET": i * 2, "SCREENS": root / "screens" / name}
        subprocess.run(
            [*tmux, "new-session", "-d", "-s", f"p{i}", "-x", "120", "-y", "40", "-c", str(root / "work" / f"app-{i}"),
             *[arg for k, v in given.items() for arg in ("-e", f"{k}={v}")],
             str(root / "bin" / name), str(root / "agent.sh")],
            env=env, check=True,
        )  # fmt: skip
    listed = subprocess.run([*tmux, "list-panes", "-a", "-F", "#{session_name} #{pane_pid}"], env=env, check=True,
                            capture_output=True, text=True).stdout  # fmt: skip
    claude = Path(env["CLAUDE_CONFIG_DIR"])
    for line in listed.splitlines():
        name, pid = line.split()
        if (i := int(name[1:])) >= CLAUDE:
            continue
        agent, cwd = str(uuid.UUID(int=900_000 + i)), root / "work" / f"app-{i}"
        folder = claude / "projects" / "".join(c if c.isalnum() else "-" for c in str(cwd))
        folder.mkdir(exist_ok=True)
        (folder / f"{agent}.jsonl").write_text(json.dumps({"type": "user", "message": {"content": "Hi"}}) + "\n")
        started = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
        info = {"pid": int(pid), "sessionId": agent, "cwd": str(cwd), "procStart": started, "name": f"live {i}"}
        (claude / "sessions" / f"{pid}.json").write_text(json.dumps(info))


# --- measuring -----------------------------------------------------------------------------------------------------


def cpu(pid: int) -> list[float]:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return [int(v) / os.sysconf("SC_CLK_TCK") for v in fields[11:15]]


async def client(url: str, token: str, frames: list[str], changes: bool) -> None:
    from websockets.asyncio.client import connect

    protocols: Any = ["muxtower", f"bearer.{token}"]
    async with connect(url, subprotocols=protocols, max_size=None) as ws:
        await ws.send(json.dumps({"type": "subscribe", "topic": "sessions", "changes": changes}))
        async for message in ws:
            frames.append(str(message))


def listed_by(frames: list[str]) -> list[dict[str, Any]]:
    """The list a client holds after its frames, whole ones or changes."""
    held: dict[str, dict[str, Any]] = {}
    for frame in map(json.loads, frames):
        if frame["type"] == "sessions":
            held = {s["id"]: s for s in frame["sessions"]}
            continue
        held = {sid: s for sid, s in held.items() if sid not in frame["removed"]}
        held |= {s["id"]: s for s in frame["changed"]}
        if frame["order"] is not None:
            held = {sid: held[sid] for sid in frame["order"]}
    return list(held.values())


def report_sizes(frames: list[str]) -> None:
    kinds: dict[str, list[float]] = {}
    for frame in frames:
        ordered = frame.startswith('{"type":"sessions_changes"') and not frame.endswith('"order":null}')
        kind = "changes with an order" if ordered else frame[9:].split('"', 1)[0]
        kinds.setdefault(kind, []).append(len(frame.encode()) / 1000)
    for kind, sizes in sorted(kinds.items()):
        print(f"  {kind}: {len(sizes)}, p50 {percentile(sizes, 0.5):.1f} KB, p90 {percentile(sizes, 0.9):.1f} KB, "
              f"largest {max(sizes):.1f} KB")  # fmt: skip


async def measure(
    process: "subprocess.Popen[bytes]", port: int, token: str, seconds: float, report: Path, changes: bool
) -> None:
    for _ in range(150):
        try:
            _, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.close()
            break
        except OSError:
            if process.poll() is not None:
                raise SystemExit("the daemon ended at its start") from None
            await asyncio.sleep(0.2)
    got: list[list[str]] = [[] for _ in range(CLIENTS)]
    url = f"ws://127.0.0.1:{port}/v1/stream"
    clients = [asyncio.create_task(client(url, token, frames, changes)) for frames in got]
    await asyncio.sleep(WARM_UP)
    for task in clients:
        if task.done():
            task.result()
    warm = [frames[:] for frames in got]
    for frames in got:
        frames.clear()
    process.send_signal(signal.SIGUSR1)
    before, began = cpu(process.pid), time.monotonic()
    await asyncio.sleep(seconds)
    took, after = time.monotonic() - began, cpu(process.pid)
    process.send_signal(signal.SIGUSR2)
    await asyncio.sleep(1)
    for task in clients:
        task.cancel()
    used = [(b - a) / took * 100 for a, b in zip(before, after, strict=True)]
    print(f"CPU, % of a core: daemon {used[0] + used[1]:.1f} (user {used[0]:.1f}, sys {used[1]:.1f}), "
          f"its children {used[2] + used[3]:.1f}")  # fmt: skip
    listed = listed_by(warm[0] + got[0])
    assert all(listed_by(w + g) == listed for w, g in zip(warm, got, strict=True)), "the clients hold different lists"
    states = [s["state"] for s in listed if not s["archived_at"]]
    live = ", ".join(f"{states.count(s)} {s}" for s in sorted(set(states)))
    again = sum(1 for s in listed if s["resume_blocked"] is None and s["archived_at"])
    print(f"listed {len(listed)}: {len(states)} live ({live}), {again} can be started again")
    for n, frames in enumerate(got):
        equal = sum(a == b for a, b in zip([warm[n][-1], *frames], frames, strict=False))
        print(f"client {n}: {len(frames) / took * 60:.0f} list frames a minute, "
              f"{equal} of {len(frames)} equal to the one before")  # fmt: skip
        report_sizes(frames)
    held = json.loads(report.read_text())
    ms = {k: [v * 1000 for v in vs] for k, vs in held.items()}
    for name, what in (("json", "making a frame's text on the loop"), ("deflate", "compressing a frame on the loop"),
                       ("late", "the loop's lateness"), ("ticks", "capture ticks")):  # fmt: skip
        vs = ms[name]
        print(f"{what}: {len(vs)} times, p50 {percentile(vs, 0.5):.1f} ms, p90 {percentile(vs, 0.9):.1f} ms, "
              f"p99 {percentile(vs, 0.99):.1f} ms, longest {max(vs, default=0):.1f} ms")  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("seconds", nargs="?", type=float, default=60.0)
    parser.add_argument("--src", type=Path, default=Path(__file__).resolve().parents[1] / "src")
    parser.add_argument("--changes", action="store_true")
    parser.add_argument("--daemon", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.daemon:
        daemon(args.daemon)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    root = Path(tempfile.mkdtemp(prefix="mxt-bench-hub-"))
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    name = f"mxtbench{os.getpid()}"
    here = Path(__file__).resolve().parents[1]
    env = {
        "PATH": os.environ["PATH"], "LANG": "C.UTF-8", "TERM": "xterm-256color", "HOME": str(root / "home"),
        "TMUX_TMPDIR": str(root), "CLAUDE_CONFIG_DIR": str(root / "home" / ".claude"),
        "CODEX_HOME": str(root / "home" / ".codex"), "PYTHONPATH": f"{args.src.resolve()}:{here}",
        "MUXTOWER_CONFIG": str(root / "none.toml"), "MUXTOWER_STATE_DIR": str(root / "state"),
        "MUXTOWER_HOST": "127.0.0.1", "MUXTOWER_PORT": str(port), "MUXTOWER_TMUX_SOCKET": name,
        "MUXTOWER_ADOPT_SOCKETS": "", "MUXTOWER_NAME": "bench", "MUXTOWER_SERVE_UI": "false",
        "MUXTOWER_CONCIERGE_ENABLED": "false", "MUXTOWER_UPDATES_CHECK": "false", "MUXTOWER_NO_SETUP": "1",
    }  # fmt: skip
    (root / "home" / ".codex").mkdir(parents=True)
    (root / "none.toml").write_text("[plan_usage]\nenabled = false\n")
    tmux = ["tmux", "-L", name]
    process = None
    try:
        token = seed(root, env)
        panes(root, tmux, env)
        with (root / "log").open("wb") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "tests.bench_hub", "--daemon", str(root / "report")],
                env=env, cwd=root, stdout=log, stderr=log,
            )  # fmt: skip
        print(f"source: {args.src.resolve()}")
        try:
            asyncio.run(measure(process, port, token, args.seconds, root / "report", args.changes))
        except BaseException:
            print((root / "log").read_text()[-3000:], file=sys.stderr)
            raise
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        subprocess.run([*tmux, "kill-server"], env=env, check=False, capture_output=True)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
