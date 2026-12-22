# Install and reach it from your phone

[README](../README.md) · [Install](install.md) · [Web app](web-app.md) · [More than one computer](multi-machine.md) · [Teams](teams.md) · [Agents](agents.md) · [Configuration](configuration.md) · [Security](security.md) · [Design](design.md)

## Quick start

Needs Python 3.11+, tmux (`brew install tmux`, `sudo apt install tmux`, …) and pipx, on the machine your agents run on. Without tmux, `muxtower serve` and `muxtower pair` warn with the command that installs it there, and no session starts.

```sh
pipx install muxtower        # or, with Homebrew: brew install jiaton/muxtower/muxtower (tmux comes with it)
muxtower setup               # checks, a background service, how your phone connects, pairing: questions in the terminal
cd ~/code/my-project
muxtower run claude          # starts the daemon if needed, opens Claude Code in a managed tmux session
muxtower pair                # prints a one-time code
```

The first time you run `muxtower` (or `muxtower run`, `muxtower pair`) on a machine where nothing is set up yet, it offers `muxtower setup`; "no" is remembered. Without a terminal (a script, a service) nothing is asked, and `MUXTOWER_NO_SETUP=1` turns the offer off. Run `muxtower setup` again any time: it shows each current value and changes only what you pick (`muxtower setup service`, `connection`, `pair` or `check` goes to one step). In an agent's shell (inside Claude Code, or a muxtower session) it only reports.

Open the daemon's address on your phone and enter the code. The daemon cannot know which address your phone uses (LAN, tailnet, tunnel), so it does not guess; once you set `public_url`, `muxtower pair` also shows a QR code you can scan.

For the app to install on the phone and send notifications, the daemon needs an HTTPS address: [your own domain](#your-own-domain-reachable-from-anywhere) behind any reverse proxy or tunnel, or, quickest, [Tailscale](#quickest-tailscale) with one more command, `muxtower expose tailscale`, before `muxtower pair`.

Once a device is paired, `muxtower pair` (and `--join`, `--leave`, `--revoke`) waits for you to allow it in Todo on that device (a push takes you there): an agent on this machine can run the command too. Lost every device? Stop the daemon, delete `<state>/pairing-latch` (`~/.local/state/muxtower/pairing-latch` by default), start it, then `muxtower pair` ([Security](security.md)).

Start the daemon from a normal terminal, not from inside Claude Code: what it starts there keeps that session's sandbox (on macOS, logins then can't reach the Keychain) and its provider settings. `muxtower run` won't start a daemon there, `muxtower serve` warns, and if muxtower's tmux server was started there, `tmux -L muxtower kill-server` (it ends muxtower's sessions) starts it afresh.

Detach with the usual tmux keys (`Ctrl-b d`); the agent keeps running. Agents you already started in plain tmux are picked up automatically.

## Commands

| | |
|---|---|
| `muxtower` | status: is the daemon running, its live sessions and which need you (archived and hidden ones are only counted, in one line); sessions a restart interrupted are listed below, to start again (all, some, or not now) |
| `muxtower run AGENT [ARGS…]` | start an agent (`claude`, `codex`, …) in a managed tmux session; `-d` to stay detached, `-n` to name it |
| `muxtower attach [NAME]` | open a live session in this terminal, never an archived one (a hidden one only when named; one a restart interrupted is started again first) |
| `muxtower pair` | add a device with a one-time code (and a QR code when the address is known: `--url` or `public_url`). `--revoke NAME` removes one. `--join HUB --code CODE` joins this daemon to another as a node; `--leave` stops |
| `muxtower setup` | set this machine up, in plain questions: tmux and agents, a background service, how the phone connects (LAN or Tailscale), pairing; again later to change one |
| `muxtower expose` | show the configured primary, LAN and public addresses |
| `muxtower expose lan` | serve the daemon on this machine's private LAN addresses, on networks you approve, following network changes (no restart) |
| `muxtower expose tailscale` | serve the daemon over HTTPS on your tailnet (`tailscale serve`) and set `public_url` to that address; `--off` undoes it |
| `muxtower trigger NAME` | fire one of your triggers from your own script: `--data FILE` (or `-` for stdin) for the event, `--key KEY` for its dedupe key; `--list` lists them. See [Triggers](#triggers) |
| `muxtower forget-lineage SESSION_ID` | forget where a Remote Control session came from (a fork shown under the wrong session): it is worked out again when the daemon restarts; `--all` for every session |
| `muxtower serve` | run the daemon in the foreground (systemd, Docker). `muxtower run` starts it for you otherwise |
| `muxtower daemon install` | macOS: create the headless `MuxTowerAgent.app` wrapper and install the daemon and tmux LaunchAgents (`--force` to rebuild the app, `--restart-tmux` to replace an existing unmanaged tmux server) |

## Triggers

A trigger turns an outside event into work for an agent: delivered to a session as a task, a new session started for it, or a push. Add them in the app. They are kept on the hub; on a node, `muxtower trigger` passes the event on to it.

From a script on any of your machines (a watcher, a cron job):

```sh
muxtower trigger deal-watch --data event.json      # JSON, or plain text, sent as a string
my-watcher | muxtower trigger deal-watch --data - --key item-42
muxtower trigger --list                            # name, enabled, action, last outcome
```

It prints one line, such as `deal-watch: delivered → buyer (3f2a…)`, and exits 0 when the daemon took the event (delivered, started, notified, filtered, deduped, paused, rate_limited, not_approved), 1 when its action failed, 2 for an unknown trigger or a daemon error. An event carries at most 64 KB. It waits up to 75 s for an answer (a node asks its hub, and a start action may wait on another machine); with none even then, the event may have been taken, so resend it only with `--key`. `--list` waits 20 s.

An agent can make a trigger too, when you ask it to watch something outside muxtower (a mail, a price, a CI webhook, a file appearing; never to hand a teammate work, which is `send_task`) ([Teams](teams.md)). It delivers to that agent's own session, unless you aim it elsewhere when you edit it, and fires nothing until you approve it, from the notification or the session that made it, where it waits as its prompts do; until then its events are logged as `not_approved` and dropped.

From another program, with the trigger's secret (shown once, when it is made or rotated), at the hub's LAN address (run `muxtower expose lan` and restart first):

```sh
curl -X POST "http://192.168.1.10:8731/v1/triggers/TRIGGER_ID/fire?key=item-42" \
  -H "X-Muxtower-Trigger-Secret: $SECRET" -H "Content-Type: application/json" \
  -d '{"deal": {"title": "Desk lamp", "price": 19.5}}'
```

Prefer the header: `/fire/SECRET` is there for senders that cannot set one, but the secret then shows in proxy logs. In v1, firing through the public hostname does not work; use the LAN address.

## Reach it from your phone over HTTPS

The daemon listens on `127.0.0.1:8731`. Put HTTPS in front of it: the app needs a secure context to install on the home screen and to receive notifications. Then tell the daemon its address, so pairing codes point there:

```toml
# ~/.config/muxtower/config.toml
public_url = "https://muxtower.example.com"
```

There are two ways to do it. Both are first-class: muxtower brings its own authentication either way, and works behind whatever you already run.

## Quickest: Tailscale

No domain, no open port; only devices on your tailnet can reach the daemon. With Tailscale signed in on this machine and on the phone:

```sh
muxtower expose tailscale     # → https://<machine>.<tailnet>.ts.net, written to the config as public_url
```

It runs `tailscale serve` for you, which keeps serving across restarts. The first time, Tailscale may ask you to turn on HTTPS for the tailnet; on Linux it needs root or `sudo tailscale set --operator=$USER` once.

## On a trusted LAN

**Plain HTTP sends tokens unencrypted.** The app cannot install or receive push notifications over LAN HTTP. For HTTPS, use `muxtower expose tailscale`.

1. Run `muxtower expose lan` once. It asks which networks to serve: **only networks I approve** (the default; the network this machine is on now is approved at once) or **any private network** (cafés and hotels too). Without a terminal, or with `--approved`, it takes the first; `--any-private` takes the second.
2. The running daemon picks it up within 5 seconds: no restart. From then on it listens on this machine's current private addresses on approved networks and follows changes (a new address, another network). It never listens on a public, link-local, CGNAT (Tailscale's), IPv6 or tunnel address, nor on 0.0.0.0.
3. Run `muxtower pair`. Without a `public_url` its QR code opens the machine's `.local` name (`http://build-box.local:8731`), which stays the same when the network or the address changes, so the pairing survives a switch; with one, `muxtower pair --lan` shows it. If the phone cannot open the name, use the address printed under the code: that pairing breaks when the address changes.

On another network LAN stays off. Run `muxtower expose lan` there to approve it as well. A network is its private subnet, its router's address and its router's MAC address: a new router means approving again ("router changed or not identified"). A phone's hotspot works too. If the router's MAC address cannot be read, `muxtower expose lan` asks for it for about 6 seconds, then says why and what to do; nothing is approved, and a fixed listener you had is still served. Two networks with the same three count as one. A network without a router (a cable between two machines) is approved only when you say so (a yes at the prompt, or `--no-router-network 10.9.0.0/24`).

- The `.local` name: macOS always has one. On Linux install avahi-daemon (or turn on mDNS in systemd-resolved); without either, set one with `muxtower expose lan --name build-box.local`.
- `muxtower expose` shows LAN mode, its name, the networks here and whether each is approved, and the addresses it serves. In approved mode it, like `muxtower pair`, first asks a router whose MAC address is not known now (up to five empty UDP datagrams to its discard port, about 6 seconds at most). `--forget` stops approving the networks this machine is on; `--off` turns LAN off, forgets every approved network and removes the fixed listeners below.
- Your paired devices get a notice (Todo and a push) whenever the config file widens what LAN mode serves: LAN turned on, any private network, a network approved. Agents run as you and can edit that file; if you did not, run `muxtower expose lan --off`.
- A phone that opens the LAN address on another network can be answered by whoever takes that name or address there, and lose its token: away from your networks, use Tailscale.

**Fixed listeners (advanced).** `muxtower expose lan --ip 192.168.1.20` adds one fixed address (`extra_hosts`), bound only when the daemon starts, on any interface and with no Host check; `--all` opens **every IPv4 interface**, including public ones. Restart after either. A failed one shows in Settings › Machines. The first `muxtower expose lan` moves fixed addresses it would serve itself over to LAN mode and says which it keeps and why; in approved mode it removes 0.0.0.0, which approval cannot limit.

## Your own domain, reachable from anywhere

Any device with a browser can then use it, with no VPN app. Use what you already have:

- **Caddy** (certificates are automatic):
  ```
  muxtower.example.com {
      reverse_proxy 127.0.0.1:8731
  }
  ```
- **Cloudflare Tunnel** (no open port): a named tunnel with a public hostname pointing at `http://127.0.0.1:8731`. `cloudflared tunnel --url http://127.0.0.1:8731` gives a throwaway address to try it.
- **nginx, Traefik, a load balancer**: any reverse proxy that passes WebSocket upgrades.

On the open internet, muxtower's own authentication is the lock (see [Security](security.md)): every device has its own revocable token, pairing codes are single-use, expire in five minutes and are rate-limited, wrong tokens are limited per address, and only a wrong credential answers 401/403, so fail2ban or your WAF can ban whoever is guessing.

**Add your own sign-in in front if you like** (Cloudflare Access, an SSO proxy such as oauth2-proxy or Authelia, a password gate). The gate must let `OPTIONS` requests through unauthenticated. The simplest setup is to sign in to the gate once in each browser: its cookie then covers the app, the API and the WebSocket, and the daemon's own token travels in `Authorization` (which gates usually ignore). If the gate is off-site and nobody has signed in, the app says so and links to the daemon, instead of retrying; it never sends anything a gate would count as a password guess. Nodes reach a hub behind a gate that wants a header of its own through `hub.headers`, and `pairing.mode = "shared"` is for gates that must know every token. For a device to pair by request through the gate (a car's browser, a new computer), let `POST /v1/pair/requests` and `POST /v1/pair/requests/status` through as you let `/v1/pair/claim` through.

**Behind a proxy on the same machine**, make it send `X-Forwarded-For`: muxtower trusts that header from `trusted_proxies` (loopback by default) and nothing else. A proxy that sends none makes every request look made on the daemon's own machine: rate limits count them all as one address, wrong tokens are not limited, and a pairing request is shown as made on this computer. The daemon logs a warning when that happens.

**Behind a proxy on another machine or in a container**, add its address to `trusted_proxies` too. Until then its `X-Forwarded-For` is ignored and all its clients count as one address, the proxy's: one that guesses tokens has them all limited. The daemon logs a warning the first time a private address sends that header untrusted.

## Take it off the internet

Settings › This device › How this device reaches each daemon says whether a path is public. How to close one:

- **Tailscale Funnel**: Turn public exposure off, there. It keeps the tailnet address. Where muxtower cannot do it safely (something else on the same port, an older Tailscale), run `tailscale funnel --https=443 off`, which takes the tailnet address too, then `muxtower expose tailscale`.
- **Cloudflare Tunnel**: remove its public hostname in Cloudflare, or stop the tunnel where it runs. muxtower cannot do either for you.
- **Another proxy**: remove its route to muxtower, or let only your network use it.
- **A listener on every interface**: `muxtower expose lan --off` removes the fixed ones; `host = "0.0.0.0"` (or `"::"`) in the config goes back to `127.0.0.1`. Restart muxtower after either.

Removing `public_url` closes nothing: it is only the address muxtower tells devices.

## Run it as a service

`muxtower setup` installs it (the Background service step), runs it at once when no other daemon holds the port, and removes it again (your sessions keep running in tmux either way):

- **Linux**: a systemd user unit, `~/.config/systemd/user/muxtower.service`, enabled, plus linger (`loginctl enable-linger`) so it keeps running while you are logged out and starts at boot. Setup never runs sudo: where linger needs an administrator it prints the command. Logs: `journalctl --user -u muxtower`.
- **macOS**: a launchd agent, `~/Library/LaunchAgents/dev.muxtower.daemon.plist`, started at each login (login agents run while you are logged in). Log: `~/.local/state/muxtower/daemon.log`.

The service runs `<python> -m muxtower serve` with the Python of this install (for Homebrew its `opt` path, which outlives upgrades), restarts after a failure (every 5 s, at most 5 times in 2 minutes; launchd after a crash), and carries the PATH of the terminal setup ran in (without an active virtualenv's bin), so it finds tmux and your agents, plus `MUXTOWER_CONFIG`, `MUXTOWER_STATE_DIR`, `XDG_CONFIG_HOME` and `XDG_STATE_HOME` when set; nothing else, never a key. Installed your agents somewhere new? Run `muxtower setup service` and pick Update. Setup changes only a file it wrote, never restarts a running daemon for you, and does not start the service while a daemon started another way holds the port (it says how to switch). Once installed, `muxtower run` and `muxtower pair` start the service instead of a daemon of their own. It cannot install one for muxtower run from a source checkout, or one installed for a single run (uvx, pipx run).

By hand, the unit is:

```ini
# ~/.config/systemd/user/muxtower.service
[Unit]
Description=muxtower

[Service]
ExecStart=%h/.local/bin/muxtower serve
Restart=on-failure
# Stopping or restarting muxtower ends muxtower only, not the tmux server your agents run in.
KillMode=process

[Install]
WantedBy=default.target
```

```sh
systemctl --user enable --now muxtower && loginctl enable-linger "$USER"
```

Installed with Homebrew, a service starts `$(brew --prefix)/opt/muxtower/bin/muxtower serve`: that path stays the same across upgrades, while the `Cellar/muxtower/<version>` one goes with the version.

### macOS: keep privacy permissions (TCC)

```sh
muxtower daemon install
```

On macOS, this builds a headless background bundle at `~/Library/Application Support/muxtower/MuxTowerAgent.app` (`dev.muxtower.agent`, `LSUIElement = true`) and installs two LaunchAgents (`dev.muxtower.daemon` and `dev.muxtower.tmux`) that both run through it. Keeping `tmux -L muxtower -D` as a direct child of `MuxTowerAgent.app` preserves the macOS TCC responsible-process chain while letting daemon restarts leave live agent sessions running.

Grant macOS Privacy & Security permissions once to `MuxTowerAgent` (and enable `chrome://inspect/#remote-debugging` in Chrome if agents use Chrome DevTools). Subsequent `pipx upgrade muxtower` runs and re-installs keep the existing `MuxTowerAgent.app` binary and signature untouched unless `--force` is passed.

## Updating

**From the app.** On the hub's page (Settings › Machines › the hub), *Update to X* shows as soon as a newer release is out. After a confirmation the hub installs it on itself and starts again on it: sessions keep running (tmux is not the daemon's child, and the daemon keeps its process id, so systemd or launchd see no stop), and the app follows the steps (downloading, installing, checking, restarting) and reconnects. Every download happens first, so no network changes nothing; the muxtower wheel must match the sha256 PyPI gives for it; the environment is copied before the offline install (twice its size must be free, before the download and after it) and put back as it was if the install or the check after it fails. The hub installs with the tool that made the install, pinned to that release for this run only: pipx (`pipx upgrade`, version 1.4 or later; proven on 1.4.3, 1.17.10 and 1.21.4, a venv pipx made with uv included); an update may refresh pipx's shared libraries (online, before anything else changes), and a rollback leaves them refreshed, uv (`uv pip install` into the tool's environment), or pip in muxtower's own virtual environment; `pipx list` or `uv tool list` then show the new version, and a later `pipx upgrade` or `uv tool upgrade` works as before. It cannot from a system Python, an environment it may not write, a container (rebuild the image instead), Windows, a Homebrew install (update it with brew), or an install it cannot tell the kind of: the page then says why and shows the commands below. Only a paired device may ask (not the local `muxtower` command's token), and only for the newest release the hub itself found on PyPI. When a release changes what confines the concierge (its guard, `hooks/guard.py`), the update starts the concierge again once (its launch stamp), as any upgrade does.

**If the hub does not come back after an update.** Just before it restarts, the daemon logs (at WARNING, in its journal or `daemon.log`) the one command that puts the old version back, for example `mv ~/.local/share/pipx/venvs/muxtower ~/.local/share/pipx/venvs/muxtower.bad && mv ~/.local/state/muxtower/update/<run>/snapshot ~/.local/share/pipx/venvs/muxtower` (with `cp -a` in place of the second `mv` when the two are on different file systems). Run it on the machine, then start the daemon again (`systemctl --user restart muxtower`). The copy is kept until the new version has started; troubleshooting: `journalctl --user -u muxtower | grep "does not come back"` finds that line.

**By hand.** Update with the tool you installed it with, then restart the daemon (`systemctl --user restart muxtower` for the service above):

```sh
pipx upgrade muxtower            # pipx
uv tool upgrade muxtower         # uv tool
python -m pip install --upgrade muxtower   # pip, with the Python of muxtower's environment
brew update && brew upgrade muxtower       # Homebrew
```

Installed with Homebrew, the hub never updates itself from the app (brew owns its folder): the page shows brew's command. Restart muxtower straight after `brew upgrade`, which removes the version that was running at once. Sessions keep their hooks across it: these run from copies among muxtower's hook files, through brew's `opt` path.

**Being told about a newer release.** Once a day the hub asks PyPI's public JSON (`https://pypi.org/pypi/muxtower/json`) which releases exist, with a plain GET that sends nothing about you; when PyPI has a newer one, it also reads the project's list of releases marked important (`https://muxtower.dev/important-releases.json`). Without internet it stays silent. When it is worth saying, a quiet line shows under the hub in the app's Settings › Machines ("0.1.229 is available · you have 0.1.201 · how to update"), with a small dot on the Settings entry; never a notification. It is worth saying when the release you run came out at least 7 days ago, or at once when a newer release fixes a security or data-loss problem. *How to update* shows the command for the way this install was made (pipx, uv tool, pip or uv pip, Homebrew, read from the install itself; otherwise each of them) and links to the release history. × hides it on every device for 7 days, or until a newer important release. Turn it off with `updates.check = false` (Settings → Updates). A daemon run from a source checkout never asks.

Computers joined to a hub never ask: they follow their hub's version as `hub.update` says ([More than one computer](multi-machine.md)), so update the hub and they come along.
