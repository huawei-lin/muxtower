"""Whether a folder is the team's own, decided on the machine where it is: the same repository (git common dir,
any worktree) as a team folder (one where a session of the same project and runtime got past trust), and
nothing it makes the agent run differs from that team folder's (`compare.py`): in every worktree of the
repository when trusting the folder trusts the whole repository (`wide`), else in its own. Every other case
says why, and the owner answers."""

import os
from dataclasses import dataclass

from muxtower.runtimes.spec import TrustConfig
from muxtower.teamtrust.compare import Declined, compare, same_file
from muxtower.teamtrust.repo import Repository, at_or_above, repository_of, worktrees_of


@dataclass(frozen=True)
class Decision:
    trusted: bool
    why: str  # trusted: what matched; else why the owner answers
    folder: str  # the folder decided on (real path)
    repository: str | None = None  # its git common dir
    matched: str | None = None  # the team folder it matched
    compared: int = 0  # items of the runtime's `[trust]` compared
    wide: bool = True  # compared in every worktree of the repository (else the folder's own)


def _team_repositories(folders: list[str], home: str) -> list[tuple[str, Repository]]:
    found = []
    for folder in folders:
        real = os.path.realpath(folder)
        if os.path.isdir(real) and (repo := repository_of(real)) and not at_or_above(repo.worktree, home):
            found.append((real, repo))
    return found


def decide(
    folder: str, pane_folder: str | None, team_folders: list[str], trust: TrustConfig, home: str, wide: bool = True
) -> Decision:
    """Blocking (reads small files). `folder`: the session's; `pane_folder`: where its pane says it is; `wide`:
    trusting it trusts its whole repository (or the dialog does not say it does not)."""
    real = os.path.realpath(folder)
    if pane_folder is None or os.path.realpath(pane_folder) != real:
        return Decision(False, "its pane is in another folder", real)
    repo = repository_of(real)
    if repo is None:
        return Decision(False, "not in a git repository muxtower can read", real)
    if at_or_above(repo.worktree, home):
        return Decision(False, "a repository at or above the home folder", real, repo.common_dir)
    same = [(f, r) for f, r in _team_repositories(team_folders, home) if r.common_dir == repo.common_dir]
    if not same:
        return Decision(False, "not a repository of its team's on this machine", real, repo.common_dir)
    worktrees = worktrees_of(repo.common_dir) if wide else [repo.worktree]
    if worktrees is None:
        return Decision(False, "a worktree of its repository cannot be read", real, repo.common_dir)
    worktrees = sorted({*worktrees, repo.worktree})
    if any(at_or_above(w, home) for w in worktrees):
        return Decision(False, "a worktree of its repository is at or above the home folder", real, repo.common_dir)
    others = [(w, repository_of(w)) for w in worktrees if w != repo.worktree]
    if any(r is None for _, r in others):
        return Decision(False, "a worktree of its repository cannot be read", real, repo.common_dir)
    # Each worktree's own git config (`config.worktree`): git runs there once it is trusted, and a filesystem
    # monitor it names would run with it.
    configs = [("its worktree's own git config", repo.git_dir)]
    configs += [(f"the git config of the worktree {w}", r.git_dir) for w, r in others if r is not None]
    why = ""
    for team_folder, team_repo in same:
        try:
            for what, git_dir in configs:
                if not same_file(os.path.join(git_dir, "config.worktree"),
                                 os.path.join(team_repo.git_dir, "config.worktree")):  # fmt: skip
                    raise Declined(f"{what} differs from the team folder's")
            compared = compare(real, repo.worktree, team_repo.worktree, trust, worktrees)
        except Declined as exc:
            why = why or str(exc)
            continue
        except OSError:
            why = why or "a file to compare cannot be read"
            continue
        return Decision(True, "the team's repository", real, repo.common_dir, team_folder, compared, wide)
    return Decision(False, why, real, repo.common_dir)
