"""`muxtower setup`'s steps as data, and the plain question-and-answer runner that walks them.

A step is a title, a question, its current value, its options (the first is the default) and what applying one
does. Everything a step touches outside the process (the daemon, the service managers, the terminal, the clock)
comes through `Context`, so tests replace all of it."""

import tempfile
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from muxtower.cli.client import LocalDaemon
from muxtower.cli.setup.system import System
from muxtower.config import Settings


def clean(text: object) -> str:
    """Text safe to print to the terminal: control and format characters (escape sequences, C1, bidi marks) are
    dropped. Device names and other values the daemon or another program give are not ours to trust."""
    return "".join(c for c in str(text) if unicodedata.category(c) not in ("Cc", "Cf"))


@dataclass
class Context:
    daemon: LocalDaemon
    load: Callable[[], Settings]  # the settings as the config file says now (a step may change it)
    system: System
    ask: Callable[[str], str]
    out: Callable[[str], None]
    platform: str
    env: Mapping[str, str]
    home: Path
    now: Callable[[], datetime]  # aware, UTC
    clock: Callable[[], float]  # monotonic seconds
    sleep: Callable[[float], None]
    python: str  # the interpreter a service runs, by a path that outlives an upgrade (`stable_python`)
    prefix: str  # the environment muxtower runs from (`sys.prefix`)
    module_file: str  # muxtower's own `__file__`
    inside_claude: bool = False
    temp_dir: str = field(default_factory=tempfile.gettempdir)  # an install under it lasts for this run only
    steps_run: list[str] = field(default_factory=list)

    @property
    def settings(self) -> Settings:
        return self.daemon.settings

    def reload(self) -> None:
        """After a step changed the config file, the next steps read it again."""
        settings = self.load()
        self.daemon.settings, self.daemon.url = settings, settings.local_url

    def say(self, *lines: str) -> None:
        for line in lines:
            self.out(clean(line))


@dataclass(frozen=True)
class Option:
    key: str
    label: str
    detail: str = ""


@dataclass(frozen=True)
class Outcome:
    ok: bool
    lines: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    question: str
    current: Callable[[Context], str]
    options: Callable[[Context], list[Option]]
    apply: Callable[[Context, Option], Outcome]


TRIES = 3


def wait_up(ctx: Context, seconds: float = 10.0) -> bool:
    """Whether the daemon answers within `seconds` (a service just started)."""
    end = ctx.clock() + seconds
    while ctx.clock() < end:
        if ctx.daemon.running():
            return True
        ctx.sleep(0.5)
    return ctx.daemon.running()


def choose(ctx: Context, options: list[Option], prompt: str) -> Option:
    """The option picked by number; Enter or end of input: the first. A wrong answer asks again, then the first."""
    if len(options) == 1:
        return options[0]
    for _ in range(TRIES):
        try:
            answer = ctx.ask(prompt).strip()
        except EOFError:
            return options[0]
        if not answer:
            return options[0]
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1]
        ctx.say(f"Type a number from 1 to {len(options)}, or Enter for 1.")
    return options[0]


def yes(ctx: Context, question: str, default: bool) -> bool:
    try:
        answer = ctx.ask(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
    except EOFError:
        return default
    return default if not answer else answer in ("y", "yes")


def run_step(ctx: Context, step: Step) -> Outcome:
    ctx.say("", f"== {step.title} ==", f"Now: {step.current(ctx)}")
    options = step.options(ctx)
    if len(options) > 1:
        ctx.say(step.question)
        for number, option in enumerate(options, 1):
            ctx.say(f"  {number}. {option.label}" + (" (Enter)" if number == 1 else ""))
            if option.detail:
                ctx.say(f"     {option.detail}")
    picked = choose(ctx, options, "Choice: ")
    outcome = step.apply(ctx, picked)
    ctx.say(*outcome.lines)
    ctx.steps_run.append(step.key)
    return outcome


def run_steps(ctx: Context, steps: list[Step]) -> list[tuple[Step, Outcome]]:
    """Each step in turn; a failed one is said and the next runs. Ctrl-C ends the walk (what was done stays)."""
    done: list[tuple[Step, Outcome]] = []
    for step in steps:
        try:
            outcome = run_step(ctx, step)
        except KeyboardInterrupt:
            ctx.say("", "Setup stopped; what was done stays. `muxtower setup` goes on from here.")
            break
        done.append((step, outcome))
        ctx.reload()
    if done:
        ctx.say("", "Setup:")
        for step, outcome in done:
            ctx.say(f"  {step.title}: {step.current(ctx)}" + ("" if outcome.ok else " (not done, see above)"))
    return done


def report(ctx: Context, steps: list[Step]) -> None:
    """Each step's current value, changing nothing."""
    for number, step in enumerate(steps, 1):
        ctx.say(f"{number}. {step.title}: {step.current(ctx)}")


def pick_steps(ctx: Context, steps: list[Step]) -> list[Step]:
    """On a machine set up before: which steps to change (numbers); Enter: none."""
    report(ctx, steps)
    try:
        answer = ctx.ask("Change which? (numbers, e.g. 2 3; Enter: nothing) ")
    except EOFError:
        return []
    picked = []
    for word in answer.replace(",", " ").split():
        if word.isdigit() and 1 <= int(word) <= len(steps) and steps[int(word) - 1] not in picked:
            picked.append(steps[int(word) - 1])
    return sorted(picked, key=steps.index)
