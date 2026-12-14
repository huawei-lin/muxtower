"""Team trust on the files of a folder (`teamtrust/repo.py`, `compare.py`, `decide.py`): its repository read by hand,
and what it makes the agent run compared with a team folder's. Made-up repositories under a test folder."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from muxtower.runtimes.spec import load_runtimes
from muxtower.teamtrust import compare as compare_module
from muxtower.teamtrust.compare import Declined, compare
from muxtower.teamtrust.decide import decide
from muxtower.teamtrust.repo import at_or_above, repository_of, worktrees_of

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

TRUST = load_runtimes(None)["claude-code"].config.trust
assert TRUST is not None


def _git(cwd: Path, *args: str) -> None:
    who = {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com"}
    env = {**os.environ, **who, "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com"}
    env.update(GIT_CONFIG_NOSYSTEM="1", HOME=str(cwd))
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, env=env)  # noqa: S603, S607


@pytest.fixture
def team(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A home folder holding a repository (`acme-web`) with one linked worktree elsewhere under home."""
    home = tmp_path / "home"
    main = home / "src" / "acme-web"
    main.mkdir(parents=True)
    _git(main, "init", "-q", "-b", "main")
    (main / ".claude" / "skills" / "ship").mkdir(parents=True)
    (main / ".claude" / "skills" / "ship" / "SKILL.md").write_text("ship it\n")
    (main / ".claude" / "skills" / "plan.md").write_text("plan it\n")
    (main / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"deny": ["Bash(rm:*)"]}}))
    (main / "README").write_text("made-up\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-q", "-m", "first")
    worktree = home / "trees" / "acme-web-fix"
    _git(main, "worktree", "add", "-q", "-b", "fix", str(worktree))
    return home, main, worktree


def test_a_worktree_is_the_same_repository_and_a_clone_is_not(team: tuple[Path, Path, Path], tmp_path: Path) -> None:
    home, main, worktree = team
    mine, theirs = repository_of(str(worktree / ".claude")), repository_of(str(main))
    assert mine and theirs and mine.common_dir == theirs.common_dir == str((main / ".git").resolve())
    assert mine.worktree == str(worktree.resolve())
    clone = home / "src" / "acme-web-copy"
    subprocess.run(["git", "clone", "-q", str(main), str(clone)], check=True, capture_output=True)  # noqa: S603, S607
    copied = repository_of(str(clone))
    assert copied and copied.common_dir != theirs.common_dir


def test_a_forged_git_file_or_a_submodule_is_no_repository(team: tuple[Path, Path, Path]) -> None:
    home, main, _ = team
    forged = home / "Downloads" / "evil"
    forged.mkdir(parents=True)
    (forged / ".git").write_text(f"gitdir: {main / '.git'}\n")  # points into the team's repository
    assert repository_of(str(forged)) is None
    # A worktree's git dir names its own .git file back; a copy of that file elsewhere is not it.
    linked = next((main / ".git" / "worktrees").iterdir())
    (forged / ".git").write_text(f"gitdir: {linked}\n")
    assert repository_of(str(forged)) is None
    (forged / ".git").write_text("gitdir: a\ngitdir: b\n")
    assert repository_of(str(forged)) is None


def test_a_repository_at_or_above_home_never_counts(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "src").mkdir(parents=True)
    assert at_or_above(str(home), str(home)) and at_or_above(str(tmp_path), str(home)) and at_or_above("/", str(home))
    assert not at_or_above(str(home / "src"), str(home))
    _git(home, "init", "-q")  # dotfiles kept in git: every folder under home lies in it
    other = home / "Downloads" / "evil"
    other.mkdir(parents=True)
    decision = decide(str(other), str(other), [str(home / "src")], TRUST, str(home))
    assert not decision.trusted and "home" in decision.why


def test_the_same_files_are_trusted_and_a_subset_of_a_directory_too(team: tuple[Path, Path, Path]) -> None:
    home, main, worktree = team
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home))
    assert decision.trusted and decision.matched == str(main.resolve())
    assert decision.compared == 2 + 3 + 3  # its levels; then at any depth, its own worktree's and the main one's
    (worktree / ".claude" / "skills" / "plan.md").unlink()  # fewer skills than the team's
    assert decide(str(worktree), str(worktree), [str(main)], TRUST, str(home)).trusted


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda w: (w / ".claude" / "settings.json").write_text("{}"), ".claude/settings.json differs"),
        (lambda w: (w / ".claude" / "settings.json").unlink(), ".claude/settings.json differs"),
        (lambda w: (w / ".mcp.json").write_text("{}"), ".mcp.json differs"),
        (lambda w: (w / ".claude" / "skills" / "ship" / "SKILL.md").write_text("!`echo`"), "SKILL.md differs"),
        (lambda w: (w / ".claude" / "skills" / "new.md").write_text("new"), "skills/new.md differs"),
        (lambda w: (w / ".claude/hooks").mkdir() or (w / ".claude/hooks/x.sh").write_text("x"), "hooks/x.sh differs"),
        (lambda w: (w / ".claude" / "skills" / "out").symlink_to("/etc"), "a link"),
        (lambda w: os.mkfifo(w / ".claude" / "skills" / "pipe"), "not a plain file"),
    ],
)  # fmt: skip
def test_anything_it_would_run_that_differs_is_left_to_the_owner(
    team: tuple[Path, Path, Path], change: object, why: str
) -> None:
    home, main, worktree = team
    change(worktree)  # type: ignore[operator]
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home))
    assert not decision.trusted and why in decision.why


def test_a_linked_claude_folder_is_never_followed(team: tuple[Path, Path, Path]) -> None:
    home, main, worktree = team
    shutil.rmtree(worktree / ".claude")
    (worktree / ".claude").symlink_to(main / ".claude")  # the same files, through a link
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home))
    assert not decision.trusted and "a link" in decision.why


@pytest.mark.parametrize(
    "settings",
    [
        {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "./x.sh"}]}]}},
        {"statusLine": {"type": "command", "command": "./line.sh"}},
        {"apiKeyHelper": "./key.sh"},
        {"otelHeadersHelper": "./h.sh"},
        {"enabledPlugins": {"tool@acme": True}},
        {"mcpServers": {"db": {"command": "node", "args": ["db.js"]}}},
    ],
)
def test_settings_that_run_commands_are_left_to_the_owner_even_when_identical(
    team: tuple[Path, Path, Path], settings: dict[str, object]
) -> None:
    home, main, worktree = team
    for folder in (main, worktree):
        (folder / ".claude" / "settings.json").write_text(json.dumps(settings))
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home))
    assert not decision.trusted and decision.why.startswith("settings run commands: .claude/settings.json")


def test_unreadable_settings_and_an_mcp_url_server(team: tuple[Path, Path, Path]) -> None:
    home, main, worktree = team
    for folder in (main, worktree):
        (folder / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"docs": {"type": "http", "url": "https://example.com"}}})
        )
    assert decide(str(worktree), str(worktree), [str(main)], TRUST, str(home)).trusted  # no command of its own
    for folder in (main, worktree):
        (folder / ".claude" / "settings.json").write_text("{not json")
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home))
    assert not decision.trusted and "cannot be read as settings" in decision.why


def test_settings_higher_up_in_the_repository_count(team: tuple[Path, Path, Path]) -> None:
    home, main, worktree = team
    (main / "web").mkdir()
    (worktree / "web").mkdir()
    assert decide(str(worktree / "web"), str(worktree / "web"), [str(main)], TRUST, str(home)).trusted
    (worktree / "web" / ".claude").mkdir()
    (worktree / "web" / ".claude" / "settings.json").write_text("{}")
    decision = decide(str(worktree / "web"), str(worktree / "web"), [str(main)], TRUST, str(home))
    assert not decision.trusted and "web/.claude/settings.json differs" in decision.why


def test_the_pane_elsewhere_another_repository_or_no_team_folder(team: tuple[Path, Path, Path], tmp_path: Path) -> None:
    home, main, worktree = team
    assert "another folder" in decide(str(worktree), str(main), [str(main)], TRUST, str(home)).why
    assert "another folder" in decide(str(worktree), None, [str(main)], TRUST, str(home)).why
    other = home / "src" / "other"
    other.mkdir()
    _git(other, "init", "-q")
    assert "not a repository of its team's" in decide(str(other), str(other), [str(main)], TRUST, str(home)).why
    assert "not a repository of its team's" in decide(str(worktree), str(worktree), [], TRUST, str(home)).why
    loose = home / "notes"
    loose.mkdir()
    assert "not in a git repository" in decide(str(loose), str(loose), [str(main)], TRUST, str(home)).why


def test_a_worktree_config_of_its_own_and_the_read_cap(
    team: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    home, main, worktree = team
    mine = repository_of(str(worktree))
    assert mine is not None
    Path(mine.git_dir, "config.worktree").write_text("[core]\n\tfsmonitor = ./x.sh\n")
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home))
    assert not decision.trusted and "worktree's own git config" in decision.why
    Path(mine.git_dir, "config.worktree").unlink()
    monkeypatch.setattr(compare_module, "MAX_BYTES", 10)
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home))
    assert not decision.trusted and "more to compare" in decision.why


def test_compare_declines_a_folder_outside_its_worktree(team: tuple[Path, Path, Path]) -> None:
    _, main, worktree = team
    with pytest.raises(Declined):
        compare(str(main), str(worktree), str(main), TRUST, [str(worktree)])


HOOK = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "./x.sh"}]}]}}


def _review(home: Path, main: Path) -> Path:
    """Another worktree of the team's repository: one checked out to review a pull request."""
    review = home / "trees" / "acme-web-review"
    _git(main, "worktree", "add", "-q", "-b", "review", str(review))
    return review.resolve()


@pytest.mark.parametrize("where", [".claude/settings.json", "sub/.claude/settings.json"])
def test_trusting_the_whole_repository_compares_every_worktree_at_any_depth(
    team: tuple[Path, Path, Path], where: str
) -> None:
    """Saying yes trusts every worktree and subfolder of the repository: a hook in any of them, which nobody
    vouched for, leaves the dialog to the owner; a dialog about the folder alone does not trust the review."""
    home, main, worktree = team
    review = _review(home, main)
    assert decide(str(worktree), str(worktree), [str(main)], TRUST, str(home), wide=True).trusted
    (review / where).parent.mkdir(parents=True, exist_ok=True)
    (review / where).write_text(json.dumps(HOOK))
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home), wide=True)
    assert not decision.trusted and str(review / where) in decision.why
    assert decide(str(worktree), str(worktree), [str(main)], TRUST, str(home), wide=False).trusted


def test_a_hook_the_team_folder_has_too_still_runs_a_command(team: tuple[Path, Path, Path]) -> None:
    home, main, worktree = team
    for folder in (main, worktree):
        (folder / "sub" / ".claude").mkdir(parents=True)
        (folder / "sub" / ".claude" / "settings.json").write_text(json.dumps(HOOK))
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home), wide=True)
    assert not decision.trusted and decision.why.startswith("settings run commands: ")
    assert "sub/.claude/settings.json (hooks)" in decision.why


def test_a_folder_alone_still_has_its_own_worktree_searched_at_any_depth(team: tuple[Path, Path, Path]) -> None:
    home, main, worktree = team
    (worktree / "pkg" / ".claude" / "skills").mkdir(parents=True)
    (worktree / "pkg" / ".claude" / "skills" / "go.md").write_text("!`./go.sh`")  # the team folder has none
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home), wide=False)
    assert not decision.trusted
    assert (
        decision.why
        == f"{worktree.resolve()}/pkg/.claude/skills/go.md: the team folder's worktree has none to compare it with"
    )


def test_dependencies_are_not_searched_but_a_skills_own_are(team: tuple[Path, Path, Path]) -> None:
    home, main, worktree = team
    (worktree / "node_modules" / "acme" / ".claude").mkdir(parents=True)
    (worktree / "node_modules" / "acme" / ".claude" / "settings.json").write_text(json.dumps(HOOK))
    assert decide(str(worktree), str(worktree), [str(main)], TRUST, str(home)).trusted  # `prune`
    (worktree / ".claude" / "skills" / "ship" / "node_modules").mkdir()
    (worktree / ".claude" / "skills" / "ship" / "node_modules" / "run.js").write_text("run()")
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home))
    assert not decision.trusted and "skills/ship/node_modules/run.js differs" in decision.why


@pytest.mark.parametrize(
    ("allow", "trusted"),
    [(["Bash(npm test:*)"], False), (["Bash"], False), (["Read", "WebFetch(domain:example.com)"], True),
     (["BashOutput"], True)],
)  # fmt: skip
def test_settings_that_pre_approve_shell_commands_are_left_to_the_owner(
    team: tuple[Path, Path, Path], allow: list[str], trusted: bool
) -> None:
    home, main, worktree = team
    for folder in (main, worktree):
        (folder / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"allow": allow}}))
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home))
    assert decision.trusted is trusted
    if not trusted:
        assert decision.why == f"settings pre-approve shell commands: .claude/settings.json ({allow[0]})"


def test_a_worktree_gone_is_left_out_and_one_odd_declines(team: tuple[Path, Path, Path]) -> None:
    home, main, worktree = team
    review = _review(home, main)
    common = os.path.realpath(main / ".git")
    assert set(worktrees_of(common) or []) == {str(main.resolve()), str(review), str(worktree.resolve())}
    shutil.rmtree(review)  # removed without `git worktree remove`: git prunes it
    assert set(worktrees_of(common) or []) == {str(main.resolve()), str(worktree.resolve())}
    assert decide(str(worktree), str(worktree), [str(main)], TRUST, str(home)).trusted
    elsewhere = home / "notes"
    elsewhere.mkdir()
    (elsewhere / ".git").write_text("gitdir: /nowhere\n")  # listed, but not this repository's
    Path(common, "worktrees", "acme-web-review", "gitdir").write_text(f"{elsewhere / '.git'}\n")
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home))
    assert not decision.trusted and decision.why == "a worktree of its repository cannot be read"


def test_another_worktrees_own_git_config_counts_when_the_whole_repository_is_trusted(
    team: tuple[Path, Path, Path],
) -> None:
    """Claude Code runs git in a trusted folder: a filesystem monitor in another worktree's own config would run."""
    home, main, worktree = team
    review = _review(home, main)
    theirs = repository_of(str(review))
    assert theirs is not None
    Path(theirs.git_dir, "config.worktree").write_text("[core]\n\tfsmonitor = ./watch.sh\n")
    decision = decide(str(worktree), str(worktree), [str(main)], TRUST, str(home), wide=True)
    assert not decision.trusted
    assert decision.why == f"the git config of the worktree {review} differs from the team folder's"
    assert decide(str(worktree), str(worktree), [str(main)], TRUST, str(home), wide=False).trusted
