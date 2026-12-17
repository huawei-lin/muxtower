# Releasing: the Homebrew tap

How a release reaches Homebrew users. The rest of a release (the release candidate, PyPI, the public app, the
website) is in [AGENTS.md › Release](../AGENTS.md).

## What happens

Users install with `brew install jiaton/muxtower/muxtower` from the tap repository `jiaton/homebrew-muxtower`
(a fork sets `HOMEBREW_TAP`). Its `Formula/muxtower.rb` is generated from
[`packaging/homebrew/muxtower.rb`](../packaging/homebrew/muxtower.rb) on every tag. Edit the template here: a change
made in the tap is overwritten by the next release.

- **The release candidate** (`.github/workflows/release-candidate.yml`):
  - `homebrew-resolve` builds the sdist and resolves the formula's resources once, with
    `brew update-python-resources`. It keeps them as data, `resources.json` (`[{name, url, sha256}]`).
  - `homebrew-rc` composes the formula from the template and that file, then audits it (`--strict`), builds it from
    source and tests it, on macOS and on Linux.
  - `gate` requires both.
- **The tag** (`.github/workflows/release.yml`):
  - `homebrew-build` has no secrets. It does four things:
    - fetches the release candidate's `resources.json`;
    - waits for PyPI to list the sdist, which must be the one built;
    - stops if the tap already has this version or a newer one;
    - composes the formula, then audits, builds and tests it on Linux.
  - `homebrew-push` holds the tap's deploy key. It composes the formula again, which must be byte for byte the
    tested one, and pushes it as the only change.
  - Both jobs need only `pypi`, so a failure here never holds up or undoes the PyPI publish, the public app or the
    website.

`scripts/homebrew/render.py` is the only thing that writes the formula. It writes Ruby only from the template at the
checked-out commit. Each value it fills in must pass its checks first:
- urls: `https://files.pythonhosted.org/…`;
- sha256: 64 hex digits;
- names: `[A-Za-z0-9._-]`;
- no other fields.

Resolving runs third-party build hooks, so nothing else crosses from it.

## Switches (repository variables)

| Variable | Effect |
|---|---|
| `DEPLOY_HOMEBREW` | `true`: the homebrew jobs run, and the release candidate's gate requires them. Anything else: they are skipped. |
| `HOMEBREW_RC_REQUIRED` | `false`: the release candidate's homebrew jobs still run, but a failure does not stop the gate. This is the escape for a release that cannot wait on a broken formula (a security fix). The tag then finds no passing formula (`scripts/homebrew/rc-resources.sh` requires every homebrew job of that run to have passed, and each OS's `homebrew-rc-passed-<os>` mark, which only a passing build uploads), its `homebrew-build` fails, and **the tap skips that version**: the next release brings it up to date. Unset it again afterwards. |
| `HOMEBREW_TAP` | The tap repository, when it is not `jiaton/homebrew-muxtower`. |

## When the tap update fails

The release run turns red; PyPI already has the release. Read the failed step's summary.
- If the cause was passing (PyPI slow to list the sdist, a runner problem): *Re-run failed jobs* on that run. It
  reruns only the homebrew jobs.
- If the formula itself is wrong: fix the template in a release of its own.

## Setting it up, and rotating the deploy key

The key is an SSH deploy key with write access to the tap repository only. It lives as the secret
`HOMEBREW_TAP_DEPLOY_KEY` in the environment `homebrew`, whose deployment rule allows tags `v*` only. Only
`homebrew-push` can read it.

1. `ssh-keygen -t ed25519 -N '' -C muxtower-release -f tapkey`
2. Tap repository › Settings › Deploy keys › *Add deploy key*: paste `tapkey.pub` and tick *Allow write access*.
3. This repository › Settings › Environments › `homebrew` › `HOMEBREW_TAP_DEPLOY_KEY`: paste `tapkey`. On first
   setup, create the environment with the deployment rule for tags `v*`, and set `DEPLOY_HOMEBREW` to `true`.
4. Delete the tap's previous deploy key (when rotating), then `rm tapkey tapkey.pub`.
5. The next release uses the new key; its `homebrew-push` job shows whether the push worked. Don't re-run an old
   release run to test the key: that would run its PyPI upload again.

## For users

The app and `muxtower` say `brew update && brew upgrade muxtower` for a Homebrew install. They cannot update it
themselves, because Homebrew owns its folder. Restart muxtower after the upgrade: brew removes the old version at
once.
