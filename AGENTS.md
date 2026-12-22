# AGENTS.md

muxtower: approve and drive coding agents running in tmux on a remote machine (and, optionally, Claude Code Remote Control sessions), from a phone. Server-side, headless, API-first; one Bearer token; works behind any reverse proxy. Architecture and the reasoning behind it: `docs/design.md` — read it before changing the API, auth, or state detection.

Read [CONTRIBUTING.md](CONTRIBUTING.md) before proposing or implementing features. Keep muxtower focused on managing CLI agents. Do not turn it into an IDE.

Keep the frontend and backend separate. Use the daemon’s HTTP API and WebSocket streams, support both bundled and separately hosted web clients, and keep core workflows usable in mobile and desktop browsers.

## Layout

- `daemon/` — Python package `muxtower` (one command, `muxtower`; `muxtower serve` runs the daemon). Rules: `daemon/AGENTS.md`.
- `app/` — `muxtower-app`, Vite + React PWA. Rules: `app/AGENTS.md`.
- `glasses/` — `muxtower-g2`, the Even Realities G2 glasses app (Even Hub). Rules: `glasses/AGENTS.md`.
- `site/` — `muxtower-site`, the project's website (one prerendered page with a self-playing demo; the app's demo build at `/demo/`). Rules: `site/AGENTS.md`.
- `openapi.json` — the API contract, generated from the daemon, consumed by the app. Never edit by hand.

## Commands (from the repo root)

- Regenerate the contract after any API change: `make contract` (exports `openapi.json`, regenerates `app/src/lib/api/schema.d.ts` and `glasses/src/hub/schema.d.ts`). CI runs `make contract-check` and fails on a diff.
- Everything CI runs: `make check`.
- Build the wheel with the UI inside: `make wheel` (builds `app/dist` and `glasses/dist`, copies them into `daemon/src/muxtower/web/` and `web/g2/`, runs `poetry build`).
- Release: raise `version` in `daemon/pyproject.toml` (`cd daemon && poetry version patch`), commit, and land it as `vX.Y.Z` through a release candidate: the heavy checks run on GitHub, never on the machine that lands. The land script (the owner's, outside this repository) does only cheap steps locally (`make contract`, committing a regenerated contract; `scripts/check-private.py origin/main..HEAD` before anything is pushed, as the rc branch is public; origin/main an ancestor of HEAD), then pushes HEAD to `rc/vX.Y.Z` and waits for that commit's `.github/workflows/release-candidate.yml` run: the private-term check, the full `make check`, the daemon's own checks (mypy, pytest) on the floor and the newest Python that `requires-python` allows (its `daemon` job: 3.11 and 3.15 today; `make check` runs on 3.12), and the e2e suite (the app run sharded, the speed run on a runner of its own, their reports merged for `e2e-flaky.mjs`), ending in its `gate` job. Only when that run passed, and origin/main has not moved meanwhile (else: rebase and land again), does it fast-forward main to that exact commit and push the tag, in one atomic push; the rc branch is deleted either way, and a red run burns no version. A release that fixes a security or data-loss problem also adds its version to `site/public/important-releases.json` in that commit (`"0.1.230": "security"`): the site job publishes it, and other installs' hubs then mention the update at once instead of after 7 days (`docs/design.md` › Newer releases). `.github/workflows/release.yml` runs no checks of its own: it fails before building unless the release-candidate run of the tag's exact commit succeeded (`scripts/ci/rc-green.sh`), then builds the wheel, smoke-tests it (it installs, `muxtower --version` names the tag, the apps are inside) and publishes it to PyPI, then deploys the public app (`make public-app`, `app/deploy/README.md`) and the website (`make site-deploy`, `site/AGENTS.md`) from the tag, each only where its repository variable (`DEPLOY_PUBLIC_APP`, `DEPLOY_SITE`) is `true`; likewise, where `DEPLOY_HOMEBREW` is `true`, the Homebrew tap's formula, whose resources the release candidate resolved and built on macOS and Linux (`docs/release.md`). Nodes compare versions with their hub and install the hub's from PyPI (`daemon/src/muxtower/nodes/update.py`), so raise `PROTOCOL` in `nodes/protocol.py` whenever an older peer could no longer read the link, keeping `OLDEST` (and the code speaking it) while older nodes should still link; raising `OLDEST` makes them update.

## Servers you start (dev, demo, e2e, a throwaway daemon)

The machine you work on may run the real hub (port 8731) and other projects' servers.
- Ports: never 8731. The dev daemon is `muxtower serve --dev` (port 8741), and the app's and glasses' dev servers proxy there. For anything else, take a free port (`node app/scripts/free-port-pair.mjs` prints a free pair, or bind port 0), and check that nothing answers on it before you use it. The e2e suite picks its own when `MUXTOWER_E2E_PORT` is unset, and never reuses a running server.
- In a worktree, run daemon commands with `PYTHONPATH=src` (from `daemon/`): an env shared with another checkout imports that checkout's muxtower, so you would run and test its code, not yours (the tests refuse to run then).
- Stopping: by the PID you started (save it: `cmd & echo $! > server.pid`), or the process group you started it in. Never `pkill`/`killall`, never `pkill -f '<pattern>'`, and never a `kill $(pgrep|ps|lsof …)` you did not just check: a pattern also matches the hub and other projects' processes (a `pkill -f "port 8731"` once stopped the hub for every session).
- Stop what you started before you report, and leave no dev server running.

## Tests on a shared machine

- Vitest runs at most 3 workers and 15 s per test (the configs say so: don't override them); run checks under
  `nice -n 10`, and only the tests you need until the final run.
- A failure that is only a timeout while the machine's load is high (vitest workers that can't start, a 30 s
  Playwright timeout) is load: rerun at a quieter moment. A failed assertion with a wrong value is real, even
  when it shows up only on CI: find the cause, don't widen a margin to hide it.
- A test whose result depends on the day, the time or the zone pins the clock and the zone (`vi.setSystemTime` with `toFake: ['Date']`; in the daemon an injected `clock`, as `updates/service.py` takes, or a fixed `now`), never times relative to the real now: such a test passes all day and fails near midnight, or across a clock change.
- CI retries a failed e2e test once; a test that passes only on retry is still a bug (`app/AGENTS.md`).
- Run Prettier from the package that owns the file (`app/`, `glasses/` and `site/` have their own configs). Each package's lint (or `check`) runs `prettier --check`, so `make check` enforces it: a new package with a config adds the check too.

## Rules for every change

- Behaviour that differs by runtime comes from the runtime TOML or a registry, never from comparing its name (`scripts/check-runtime-names.py`).
- What a screen says is told by what its lines look like (`[layout]`, `last_item`, `status_bar`), never by how many there are, a line's number or a column: the same words read the same at any width, height, draft and status bar (`scripts/check-screen-positions.py`).
- A bad entry in an optional feature's config disables that entry, logged; it never stops the daemon.
- This repo is generic, public-facing software. No personal names, hostnames, domains, IPs, tokens, or references to any predecessor project in code, docs, tests, fixtures, or commit messages. Examples use `example.com`, `app.example`, `127.0.0.1`.
- English only, in UI strings and docs.
- An API change lands in the same commit as its regenerated `openapi.json` and the app and glasses code that uses it.
- No secret in logs, error messages, URLs written to logs, or git history.
- Archive = end + keep: archiving is the one way a session ends (its agent ends, its history is kept); nothing
  ends without its history. Delete exists only for an archived session (an interrupted one is archived too) and removes muxtower's copy, never the
  agent's own transcript.

## Private terms

`scripts/check-private.py` (first in `make check`, and a CI step) fails when a tracked file, or the message of
a commit about to be pushed, holds one of the owner's private terms (names, projects, hosts, session ids). The
list is never in this repository: it is the Actions secret `PRIVATE_TERMS` and, on the owner's machine,
`~/.config/muxtower/private-terms.txt`; without one the check skips. A finding names the term by number only.
Test data and examples use made-up names (acme/…, "Plan the launch", build-box).
