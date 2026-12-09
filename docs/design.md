# muxtower design

muxtower lets coding agents running in tmux on a remote machine (and, optionally, Claude Code Remote Control sessions anywhere) be approved and driven from a phone. It is server-side and headless: `muxtower serve` runs next to the agents, exposes a typed HTTP + WebSocket API behind a single Bearer token, and is meant to sit behind any reverse proxy. The web app is a client of that API, nothing more.

## Pieces

| piece | what | ships as |
|---|---|---|
| `muxtower` | the one command. `muxtower serve` runs the daemon (session registry, state detection, approvals, push, API); `muxtower` (status), `run`, `attach`, `pair` manage it locally through a 0600 CLI token; `run` starts the daemon in the background if it is not running. Five commands, nothing more | console script in the `muxtower` Python package |
| `muxtower-app` | PWA client (Vite + React); talks to one or many daemons | built into the wheel and served by `muxtower serve` at `/`; also a standalone static build / container |

`pipx install muxtower` gives a working daemon **and** UI. The bundled UI is the recommended way to use it (same origin as the API, no CORS, works on plain-HTTP LANs). A separately hosted app is supported for people who want one UI across several daemons.

## Sessions

- A session is one agent process in its own tmux session on a dedicated socket (`-L muxtower`), started by `muxtower run <agent> [args]` or `POST /v1/sessions`. Only binaries from the runtime registry may be launched; the API never takes a shell string.
- The launcher sets `MUXTOWER_SESSION_ID` and a per-session `MUXTOWER_HOOK_TOKEN` in the tmux environment, so hooks fired by the agent can be tied back to the session.
- Panes are captured every `tick_seconds` (1 s), except one whose window tmux says had no output since before its last capture (`window_activity`, in whole seconds) and that nobody watches, which is read again only every 5 s; and soon after input is sent to a session or a hook reports on one, so what was typed shows at once: keys typed in a row are captured together (after 40 ms), and captures stay at least 100 ms apart however often something asks.
- Other **session sources** list sessions muxtower did not start and does not reach through tmux. Today there is one, optional (`[remote_control] enabled`): Claude Code Remote Control, Anthropic's controller API for the Claude account logged in on the daemon's machine (`muxtower.vendor.claude_rc`, a private API wrapped behind one port so a break is fixed in one module). It sees sessions started from the desktop app, the mobile apps and `claude remote-control`, on any machine (`machine` maps the opaque `environment_id` to a name from config; `origin` is where it was started).
- `SessionDirectory` is the single place that knows which source a session lives in. Routes and the stream ask it; it checks the session's `capabilities` (`screen`, `conversation`, `keys`, `resize`, `terminate`, `rename`) and answers 409 for anything a source cannot do, instead of sending keys to the wrong place. Clients choose their view from the same flags: a terminal for `screen`, the structured conversation for `conversation`.
- A Remote Control session has no screen. Its state comes from the worker's own status and the unanswered permission prompt in its event log; its conversation (`GET /v1/sessions/{id}/conversation`, stream topic `conversation`) is built from the log as typed items (prompt, reply, tool, approval, question, result) that are re-sent with the same `seq` when their status changes; Anthropic's per-turn summary becomes `Session.summary`. A poll lists active sessions every few seconds and fetches events only for sessions whose fingerprint changed; answering re-reads the log first. Approve, deny, messages and interrupt (`Escape`) go back through the same API.
- Registry, device tokens, push subscriptions and the audit log live in one SQLite file under `$XDG_STATE_HOME/muxtower/` (default `~/.local/state/muxtower/`). Config lives in `$XDG_CONFIG_HOME/muxtower/config.toml`, every key overridable by a `MUXTOWER_*` env var.

## State detection: runtime adapters

Each agent runtime is an adapter implementing one port:

```
detect(session) -> State            # current coarse state
pending(session) -> PendingAction?  # what is being asked, if anything
approve(session, option) / deny(session)
```

Sources, in priority order:

1. **Structured events (primary).** Hooks of the agent's harness, for the sessions muxtower starts: a runtime names its harness (`hooks = "claude-code"`, `"codex"`), and the harness (`hooks/ports.py` `HookHarness`, one module each, listed in `hooks/harnesses.py`) says how its agent is told to report without touching the owner's own config (`launch_args`) and how to read what it reports (`event`). Every harness muxtower knows names its events the way Claude Code does, so that is the one vocabulary (`hooks/events.py`), turned into state the same way; a harness adds only which tool calls are the agent asking the owner (Claude Code's `AskUserQuestion`, `ExitPlanMode`). Events arrive at `POST /v1/hooks/<harness>` with the session's id and its token (only the token's hash is kept). A new harness with Claude-style hooks is one module.
   - **Claude Code**: the launcher passes `--settings` with `type: "http"` hooks pointing at `/v1/hooks/claude-code` (header `Authorization: Bearer ${MUXTOWER_HOOK_TOKEN}`, `allowedEnvVars` set). Nothing is written into the user's own `settings.json`.
   - **Codex** (checked against 0.164 and 0.165; its hooks have no http type): `-c hooks={…}` adds a command hook per event that runs `hooks/relay.py` with the daemon's Python (`-I -S`, standard library only, about 20 ms), which posts the event Codex hands it on stdin and waits for the answer, so events arrive in order. It reads where to post and the token from a 0600 file of the session's (`<state>/hooks/<id>.codex.json`), since Codex starts hooks with an environment it filters. Codex runs a hook someone added only once it is trusted, keyed by where it is declared and a hash of what it runs; trust given on the command line counts (`hooks.state`), so muxtower trusts exactly the hooks it adds, for the session it starts, computing Codex's hash (SHA-256 of the sorted JSON of the normalized hook, timeouts at 3 s, the most Codex allows some events), and writes nothing into `~/.codex`. Should a Codex version hash differently, the session asks "Hooks need review" at startup (a screen rule; approving continues without trusting) and nothing runs untrusted. Codex starts such a session in its own process rather than its shared background server (it does so for any `-c`).
   - Events used:
   - `PermissionRequest` → state `needs_permission`, with `tool_name` / `tool_input` / `permission_rule` shown on the phone. The daemon answers immediately with an empty body (v0.1: report only, the dialog still appears in the terminal and is answered by keystroke). Holding the request open and answering `allow`/`deny` from the phone is a later, opt-in mode.
   - `Notification` (`permission_prompt`, `idle_prompt`, `elicitation_dialog`, `agent_needs_input`) → needs-attention states (Claude Code only).
   - `PreToolUse` / `PostToolUse` → `busy`; `Stop` → `idle` + `last_assistant_message` (replaces scraping the reply off the screen); `Interrupt` (Codex) → `idle`; `SessionStart` / `SessionEnd` → lifecycle. A turn can end with no hook: Claude Code sends no `Stop` after an interrupt (Esc, ctrl+c) or a turn a dialog ended (/login, then Esc), Codex none after a failure; so a runtime's `busy_stale_seconds` stops believing a `busy` hook once the screen has shown its input box with no sign of work for that long (60 s for Claude Code, whose spinner line or status-bar "esc to interrupt" shows through the whole turn: tool runs, subagents, compaction, API retries). A screen without the box (Claude Code's transcript view, ctrl+o, which hides work; a layout the box's pattern misses; an agent gone to its shell) ends it only after the longer `busy_stale_hidden_seconds` (600 s for both; unset, the same as `busy_stale_seconds`): a label wrong after ten minutes of reading, never a session stuck working for hours. Such an idle says so (`state_source = stale_hook`) and is no finished turn: no unread mark and no "finished" push (`turns.py`), as after the owner's Esc there is nothing to read, and in a view that hid work the turn may go on; a watcher hears nothing either, as no reply came (`watches.py` tells of a finished turn only with a new last message). An agent muxtower started runs as its pane's command, so its exit closes the pane and ends the session (`reconcile.py`). A pane whose Claude Code runs Remote Control has a second witness: its log's `result` after the owner's last message says the turn is over (a message over Remote Control can end at once, in an error, with no hook at all), so a "working" from hooks alone (no spinner on the screen) is idle at once (`state_source = remote`; `sessions/turn_end.py`, applied by the directory, a node's sessions too, since the hub reads that log). A screen at work wins: the log lags its polls. A turn that ended with no reply to that message (nothing, or an error without a word) sets the session's `unanswered` (the message): the app shows "No reply" over the message box with Retry, which sends its text again (not its images), and the glasses say so; it is no finished turn (no unread mark, no push), as "finished" would say a reply waits.
2. **Screen rules (fallback / custom).** A capture loop classifies every pane with an ordered rule list loaded from TOML (`runtimes/defaults/<name>.toml`, replaced file-by-file by `$XDG_CONFIG_HOME/muxtower/runtimes/<name>.toml`). An owner's file is a copy of the shipped one, perhaps from an older release: a field that says what the agent and its CLI are and do (marked `Shipped` in `runtimes/spec.py`: accounts, CLI options, `hold_dialog_input`, `rename_command`, …) is taken from the shipped file when the copy leaves it out, while what reads the screen (rules, prompt, menu, approve) is the copy's own. To turn off such a text field in a copy (`rename_command`, `login_command`, `login_check`, `account_home_env`, `account_default_folder`, `plan`), set it to "" (TOML has no null). Rules are data, not code: a regex and the state it means, optionally searched in the screen's last lines only (`last_lines`) for a sign that sits at the bottom, so an answer quoting it does not count (Claude Code's "working" is its spinner line or its status bar's hint, Codex's its status line). A `[menu]` section names the cursor glyph; the menu parser reads the block of choices around it (numbered or not, wrapped labels joined). A `[context]` section reads what a matched dialog asks about (`pending.tool_name`/`detail`, where no hook said): only in the dialog's own lines, from its top line down (the tool is the call right above it, not one before another item of the conversation), so a quoted dialog or an older call gives nothing; what a remote side heard asked (Remote Control, a Codex thread) wins over it. A rule may name the prompt's `kind` and read who it is from (`sender`): Claude Code's `peer-message`, a message from another session that it holds for the owner, is `pending.kind = "peer_message"`, shown as its own card (Deliver, Deny, no default). Used for runtimes without hooks, adopted panes, and as the cross-check that clears a stale hook state. The session view exposes `matched_rule`. Rules run on every pane every second, over the whole screen (DOTALL) unless `last_lines` narrows it, so each must be linear: a pattern opening with a lookahead is refused at load (anchor it, `\A(?=…)`; unanchored, it is tried at every position and each try scans to the end), and a test times every default rule on a 20 000-character screen. A runtime may name its input box (`prompt`): while the box shows at the bottom, the rules for a dialog see only the panel framed right above it (`panel_rule`: Claude Code's tips sit there), or nothing, so a dialog's words quoted in a reply or a diff make no dialog (the app would offer Deny, which is Escape, and interrupt a session at work); dialog rules also look only at the bottom (`last_lines`), a footer as the last line. An error counts only as the last thing the agent said: Claude Code's `api-error` sees only what is above the input box (`above_prompt`), its own ● line followed at most by the turn's ✻ done line, so an older error scrolled up, or one quoted in a message, is none; and a hook well after a screen's error (`ERROR_GRACE_SECONDS`) says the agent went on. And a hook since that screen showed (working, done) beats the screen's dialog, as does any hook at all a screen's trust dialog (they come at startup, before hooks): hooks report the agent's own prompts. Any other dialog of Claude Code's (a tip, /config, /model, /resume, "Resume this conversation?") is still one: after every rule that knows a dialog by name, the generic `dialog-*` rules match a footer of keys as its last line ("Enter to confirm · Esc to resume", "↓ to navigate · Esc to go back"; never the status bar's "shift+tab to cycle" or "esc to interrupt"), numbered choices with the cursor on one, or checkboxes, only where a dialog can be. It is `needs_answer` with `pending.kind = "dialog"` and its title (the first line under its top rule) as `pending.detail`; nothing picks a choice for the owner, and the app, the notification and the list say "Waiting on a Claude Code dialog: <title>". No hook reports such a dialog and Claude Code shows it while idle, so only a hook saying it went to work since ends it (an idle hook, or Claude Code's "waiting for input" notice a minute on, does not). The owner's messages and teammates' tasks wait through choice dialogs. The daemon reads the pane again before typing because a dialog can come up between captures.

A dialog rule can set `takes_text = true` for a focused field and `login = true` for an authentication step. The composer sends directly into a focused field and may require that its rule still match (`SendInput.dialog_rule`). Text for a choice dialog waits in memory on the daemon running the pane. Only a rule that recognizes a specific dialog and sets `deliver_after = true` allows automatic delivery. Other held text waits for the owner. Node link protocol 3 applies that policy and checks teammate input on the pane’s daemon. With an older node the hub checks its last reported state before sending teammate input. The session reports each held input’s ID and delivery policy. The owner can cancel one or explicitly type it into the current dialog. A login seen while messages wait invalidates those messages. When the dialog closes the session reports the discard, without exposing the text. The app remembers dismissal by notice ID on that browser, and the daemon clears the notice once a later message is sent.

When no dialog shows and only owner-controlled messages are held, a new message goes in at once, ahead of them. The owner decides what to do with the held messages.

Approval is always explicit. Approve re-reads the live screen, parses the menu, picks the requested option (or the runtime's `[approve.prefer]` choice, exposed as `pending.recommended`), and moves there with arrow keys before Enter. It never types digits, so a stray key cannot land in the next dialog. It refuses (409) when no dialog is on screen; a hook-only dialog is acted on only after it has had a second to render and its menu is readable. Auto-approve is a per-session switch, limited to the runtime's `auto_approve_states`, and acts only on dialogs the screen rules recognise. A session started by another session with auto-approve on (MCP `start_session`) inherits it where its runtime supports it.

**Queued messages.** A message typed while an agent works waits in the agent's own queue and goes in after its current step (a tool call, or the reply it is writing). A runtime may say how to send it in at once (`[send_queued]`: the keys, the sign that a message waits, and what its empty input box looks like); without that section, nothing is offered. Claude Code (2.1.335) has ctrl+x ctrl+s: every queued message goes in together, a reply being written stops there, a running command goes on in the background, and text typed in its input box goes too. So `Session.queue` is `ready` only while the session works, the sign shows and the box is empty (`draft`: text is typed there; `none` otherwise, and for an agent without such keys), and `POST /v1/sessions/{id}/send-now` reads the screen again before it presses the keys, refusing (409) otherwise. The daemon presses them, not the client over `/input`: the check and the keys stay together on the session's machine, and no client knows an agent's keys.

## API

- Versioned under `/v1`. FastAPI's OpenAPI schema is exported to `openapi.json` at the repo root and is the contract for the app (`openapi-typescript` + `openapi-fetch`); CI fails if it is stale.
- One WebSocket, `/v1/stream`: the client sends `{"type":"subscribe","topic":"sessions"}`, `{"type":"subscribe","topic":"screen","session_id":…,"history":N}` or `{"type":"subscribe","topic":"conversation","session_id":…}`; the server pushes `sessions`, `screen` and `conversation` frames (shapes in the OpenAPI schema via `/v1/stream/schema`). `{"type":"ping"}` is answered with a `pong` frame: the app asks after 25 s without any frame and takes a connection that does not answer within 5 s for dead (a phone that changed networks keeps an `open` socket nothing arrives on), dropping it and connecting again at once. It also connects at once, instead of at the end of its backoff (1 s doubling to 15 s), when the page is shown again or the network comes back, and asks an open connection then. A session's header shows a small dot: live, polling (the connection is down, queries poll), or offline. A `conversation` subscription the daemon cannot read yet (just after a restart the session may not be known, or its node not linked again) is kept: the daemon answers with an `error` frame naming its `topic` and `session_id`, tries again whenever the session list changes and after waits of 1 s doubling to 15 s, and sends its latest items once it can, which also starts following its transcript; an open conversation in the app is read again when its stream opens again, subscribes again after such an error frame, and checks for anything newer every 60 s and at a turn's end, so it always comes to agree with the daemon.
- Files for a message: `POST /v1/sessions/{id}/attachments`, the raw bytes as the body, the name in `X-Muxtower-Filename` (percent-encoded UTF-8), its type as `Content-Type`. Saved on the session's machine (a node's session: the hub passes the upload on in chunks of the link's `attachment` method, never holding it whole), written as it arrives and refused with 413 past that machine's `[attachments] max_mb` (25), in `<state>/attachments/<session>/` (0700) as `<id>-<name made safe>` (0600), kept 7 days (an hourly prune, and at each upload). A message names them by id (`SendInput.attachments`, 409 for one this session does not have) and each is pasted into the pane as its path followed by a space (shell-quoted when it has spaces or other special characters), after any pictures; never a newline, which a pane without bracketed paste takes for Enter. A session with no pane here (Remote Control only) takes pictures only (409).
- Health: `GET /v1/health` is public and returns only `{status, version}`.

## Auth

- **No accounts.** A daemon has one owner; the app keeps its daemon list (URL + token) only in the browser that added it. There is no server-side user store anywhere.
- **Device tokens.** Every paired device gets its own named token, stored hashed on the daemon, so a lost phone is revoked alone (from the app's daemon page, or `muxtower pair --revoke <name>`).
- **Transport.** HTTP: `Authorization: Bearer`. WebSocket (browsers cannot set headers): when the app is served by the daemon itself, an HttpOnly, SameSite=Strict cookie scoped to `/v1/stream` (minted by `POST /v1/stream/cookie`, accepted only with a same-origin `Origin`, never read by REST routes). Otherwise the app offers the token as a subprotocol, `Sec-WebSocket-Protocol: muxtower, bearer.<token>`, which keeps it out of URLs and logs; if that handshake is refused, it retries once with `?access_token=` and remembers that for the daemon (never `?token=`: password/token gates count an unknown `token` parameter as a guess). Before any handshake one `GET /v1/me` must succeed: a 401 carrying `X-Muxtower-Auth` (sent by the daemon on every 401 of its own) means the token was revoked; any other 401/403 means a gate in front refused, and the app shows a sign-in prompt and retries once a minute without sockets. The daemon redacts `access_token=` from access logs.
- **Pairing = one-time codes.** A device never receives a token by being shown it. Instead a short-lived (5 min), single-use pairing code is shown as a QR for `<app-url>/pair#u=<daemon-url>&c=<code>` (the fragment never reaches a server), and the new device redeems it at `POST /v1/pair/claim` for its own fresh token. Two ways to get a code:
  - `muxtower pair` on the daemon's machine (first device). The daemon cannot know which address a device will use, so without `--url`/`public_url` it prints only the code (plus the addresses it can see, as hints) and the device enters it on whatever address it opened: the bundled UI pairs with its own origin (`/pair#c=<code>` or the inline code field). With a known address it also shows a QR code;
  - **from an already-paired device**: the app's "Add another device" shows one QR carrying a fresh code for every daemon it knows, so a phone that is paired once can pair a laptop in one scan. A photographed QR is useless once redeemed or expired.
- **Shared mode.** `pairing.mode = "shared"` makes claims hand out one existing named token instead, for setups where a front gate must already know every token it lets through.
- **Public URL.** `public_url` in config is what pairing and the bundled `/config.json` advertise; behind a proxy the daemon never guesses its own address from the request.

## CORS and origins

- Default `cors.allowed_origins = ["*"]`. This is safe because auth is bearer-only: no cookies are ever sent, so a foreign page can call nothing but `/v1/health` and `/v1/pair/claim` without a token. Listing origins only tightens it. `allow_credentials` is false; allowed headers are `Authorization`, `Content-Type` and whatever `cors.extra_headers` lists (a gate's own credential header, for apps that run off the daemon's origin); preflights are cached 10 minutes.
- Browsers do not apply CORS to WebSockets; `/v1/stream` checks `Origin` against the same list (any origin by default) and always requires the token.
- A reverse proxy or gate in front must let `OPTIONS` preflights through untouched, since they carry no credentials.
- The app never goes through a proxy of its own: a hosted app talks to daemons directly from the browser, so the host never sees tokens or terminal contents.

## HTTPS

HTTPS is the expected setup, not an extra: service workers, installing the PWA and Web Push only work in a secure context (localhost excepted). `muxtower serve` binds `127.0.0.1` by default and warns when it binds anything else while `public_url` is not `https://`. Documented ways to put HTTPS in front:

1. **Tailscale** (personal use): `tailscale serve --bg 8731` → `https://<machine>.<tailnet>.ts.net`, certificate managed by Tailscale, no domain or open port.
2. **Cloudflare Tunnel**: a public hostname, no open port, TLS at Cloudflare.
3. **Caddy** (own domain): `reverse_proxy 127.0.0.1:8731`, certificates issued automatically.

A hosted HTTPS app cannot reach a plain-HTTP or private-IP daemon (mixed content, Local Network Access); such daemons use their bundled UI.

## Hosting the app

The app is a static SPA; the same build runs anywhere.

- **Bundled** (recommended): served by `muxtower serve` at `/`, same origin as its daemon. The glasses app (`glasses/`) is bundled next to it at `/g2/`.
- **Your own static host**: one-click "Deploy to Cloudflare" (Workers static assets, SPA fallback via `not_found_handling`) or fork + GitHub Pages (Actions workflow; base path from `MUXTOWER_BASE`). Add daemons by pairing.
- **A public instance** run by the project, for convenience only. It is built and deployed by public CI from tagged releases, so users can check what they run; the docs still recommend the bundled UI, because whoever serves the JS could read the tokens in that browser.

## One entry per agent

A Claude Code process can be both a tmux pane and a Remote Control session. The process writes `~/.claude/sessions/<pid>.json`, whose `bridgeSessionId` (`session_<id>`) is its Remote Control session (`cse_<id>`). The capture loop looks for that file from each pane's process down (the pane may run a shell first); the directory then lists the agent once, under its tmux id, with the remote side's name, origin, summary and conversation. Text messages to such an agent go through Remote Control (structured, cannot land in a dialog); keys go to tmux.

## A session's name

The latest deliberate name wins (`sessions/naming.py`). A name muxtower gave it (at launch, renamed in the app, or chosen by an agent starting a teammate) beats one its agent made up itself (Claude Code's `nameSource: "derived"`), and any name whose source or time is not known: a Remote Control title (claude.ai regenerates those by itself, and its session data has no field for who set a title or when: checked on the session list, the session, its metadata and its events), or a name first seen already set on the agent's side. A name the owner sets on the agent's side (the Claude app, `/rename`: `nameSource: "user"`) wins when muxtower sees it change after its own naming; Claude Code's `nameSince` is not believed for that (it stamps it anew whenever it starts and restores an old name), so muxtower keeps the name last set there (`agent_name`) and when it saw that name change (`agent_name_at`). A rename in muxtower wins again. A session muxtower never named goes by its agent's name. The rename dialog offers the agent's own name (`agent_name`).

## Launch options

A runtime's TOML lists its `permission_modes`, least to most permissive, each with the arguments it adds (`--permission-mode plan`, `--full-auto`…), one marked `usual` (what the agent does when its settings say nothing) and the dangerous ones (no asking, or no sandbox). A new session starts in the mode asked for (`CreateSession.permission_mode`), else `launch.<runtime>_mode`, else "agent": nothing added, the agent's own settings decide; then `launch.<runtime>_args`, then the request's `args` (`sessions/launch.py`). An agent's `start_session` inherits its caller's runtime, permission mode (same runtime, or the target runtime's dangerous mode when the caller runs in a dangerous mode), machine-local account ID (same machine and runtime, unless resuming), and auto-approve flag when omitted; it may ask for a mode up to the higher of the default (or usual) and its own inherited mode (never a dangerous one unless its own mode is dangerous or `launch.agents_may_escalate` is on); the mode is audited. Being an option, it is kept in `launch_args` and so across recovery; `Session.permission_mode` reads it back. The first start in bypass mode asks to accept it: a screen rule makes that `needs_trust`.

## Multiple CLI accounts per machine

An account identifies a CLI login folder on one machine. Claude Code uses
`CLAUDE_CONFIG_DIR` and Codex uses `CODEX_HOME`. The owner configures each daemon
in its own `config.toml`, read at startup.

```toml
[[accounts]]
id = "work"
runtime = "claude-code"
config_dir = "~/.agent-logins/claude-work"
label = "work"

[[accounts]]
id = "personal"
runtime = "codex"
config_dir = "~/.agent-logins/codex-personal"
label = "personal"
```

IDs are stable and unique on the machine, use the node-name syntax, and reserve
`default`. Expand `~` on that machine and require an absolute path. Skip invalid entries and log why. This includes duplicate IDs or roots and
aliases of the runtime's default root after resolving symlinks. A root
may be absent until the owner signs in. The display string is the configured label,
then the login email, then the ID. Settings lists the accounts read-only. New
session offers the chosen machine's compatible accounts alongside its implicit
Default. Show the picker only with at least two eligible choices, including
Default. Reset an incompatible selection on machine, runtime or launch-mode
changes. The account and working directory are independent.

### Runtime and session binding

Each runtime owns its account support. Its TOML and `RuntimeSpec` declare
`account_home_env`, `account_default_folder`, `auth_overrides` and a bare
`login_command`. The launcher prefixes the command with the home assignment
for an explicit account or a Default override. A named login-check adapter
provides the check, label reader and process factory, selected as hook harnesses are. A runtime without
these declarations has no selectable accounts. Validate each config entry's
`runtime` against the registered runtimes that support accounts on this machine.
A third CLI adds a runtime spec and adapter entry without changing the config
schema or launch dispatch.

For an explicit account, store the runtime, account ID, resolved canonical folder
and last label in the local session record, archive relaunch data and private tmux
launch marks. Label edits affect display only. Removing the ID or changing its
runtime or root blocks resume. Running panes and saved history keep their original
binding. Restoring the original entry permits a retry. Use a new ID for a different
folder. Signing in as a different person in the same folder replaces its login.

Default stays null and resolves at each launch using the execution machine's
current environment and standard CLI path conventions, including Claude's
separate standard metadata file and Keychain lookup. Legacy records use Default.
If the default changes and a resume cannot find its conversation in the current
Default, report the missing transcript and keep the record for retry.

Resolve one `AgentHome(runtime, root)` for the session and pass it to every
reader, including process discovery, transcripts, rollouts, media and search.
Cache by root as well as PID or conversation ID. Adopted panes use the agent
process's own home override when available. Read only the required variable and
match configured roots. If a known alternate root cannot be bound safely, keep
screen access and withhold ambiguous account, transcript and resume data. A
repository check modeled on `check-session-folders` enforces that readers use the
resolved home. Standard home paths belong in the shared resolver and runtime
adapters, including when serving a Default-only source.

For an explicit launch, `infra/tmux.py` sets only the selected runtime's home
override for that process and suppresses credential overrides that would bypass
the folder's login. Pass argv and environment values directly. Check the binding
and login before preparing hooks or starting a pane. Interrupted relaunch,
archived resume and MCP `start_session(resume=…)` use the saved account. Resolve
native resume IDs and team inheritance within the runtime and root. Report an
ambiguous match, a conflicting explicit account or a missing transcript. A
replacement cwd changes only the project directory. Failed resumes remain
retryable. Batch recovery can start other sessions and report failures by session.

Codex hooks on main already use `-c` for hooks and trust, with a per-session relay
target in daemon state. The same launch arguments work with each `CODEX_HOME`.
Claude Code hooks remain launch settings. A new login folder asks again to trust
each working folder. Codex keeps folder trust in its `config.toml`, and Claude
Code keeps folder and MCP trust in the root's `.claude.json`. muxtower shows
`needs_trust`. The owner answers once per folder per account unless auto-approve
is enabled for the prompt.

### Continue in terminal

Remote Control still uses the source's Default login. Before archiving the remote
session, the machine that will launch the terminal compares the source login
email with its own current Default login email. Use the locally read login email
from `agents/accounts.py` on each machine, independent of the display label, and
carry the comparison through the existing continuation lookup path. Refuse only a known mismatch before archive, with
“Ran on <a>; <target> would use <b>.” If either email is unknown, continue and
show “<target> will use its default login (<label or 'not identified'>)” in the
dialog before archive and in the result. That keeps Continue in terminal
available for setups whose Default does not expose an email.

Use the target's Default for the launch and run its ordinary login check there.
The existing Retry covers a failure after archive. Recompare on the execution
machine before launch and before Retry against the source email captured for
the operation, and refresh the notice if the target's login changed.
The saved source email is comparison data only. Phase 2 covers cross-machine login
pinning and preflight of credential usability before remote archive.

Nothing is archived on hope. Before the Remote Control archive, the target machine
runs every check its launch would make for the resume, without starting it: the
folder exists, tmux and the binary are found, the Default login passes its check,
and the transcript is in the login folder the launch uses. The answer comes back on
`claude_conversation` as `checked` and `unready`. These are additions, so the
protocol stays the same. A node too old to send them answers unchecked and is
refused with "update muxtower there". The same checks run again after the archive,
in the run's folder.

While the Claude desktop app's own process holds the conversation (its process
file's `entrypoint`), the check says so (`app_open`). Continue then waits for the
owner to close it there, or archives on `wait_for_app` ("Archive and wait"). After
the archive, the start waits while a process still holds the conversation, for up
to 90 s.

Archive = end + keep holds on every path. The session's archived entry (its view
and its conversation as muxtower read it) is written before the Remote Control
archive (`continuing/keeping.py`). It is removed only once the pane runs: the pane
has the transcript, and the old id leads there. It is never removed once the
archive was asked for (`close_requested`, saved before the request). After a stop,
a run that never asked, whose session Remote Control reads as active, is left
untouched and its entry is removed. A Try again goes through the same gate as a
first run (between turns, where it runs, its start checked), on Remote Control's
view read at that moment. A session Remote Control still reads as active waits under
Archived until it is used (`revive` lists it again) or tried again. Whether to keep
or drop an entry is decided by reading Remote Control now, never the poll's cache.
When Remote Control reads the session as archived and no entry is left (a late
archive, a lost answer, an entry `revive` took back), the entry is read back from
Remote Control (`_ensure_kept`).

Only what is checked before anything is archived holds up the POST. The run itself
(the archive, the wait for the app, the start) goes on in the background. The POST
answers at once with `closing` or `starting`, and the app follows GET until the run
is done or failed. A long run then cannot hit a reverse proxy's timeout. The app
treats a 502, a 504 or a lost answer on that POST as a run that may be going, and
follows GET as well. A failed start
leaves the entry under Archived, readable. A last conversation item says why the
start failed (one note, replaced on each Retry) and that Remote Control's API cannot unarchive it (writing to it in
the Claude app makes it active again). The entry offers Continue in terminal as a
Retry, which starts it without a second archive. At start, `Continuer.recover`
settles a run the daemon stopped in the middle of: it leaves the session untouched,
or archived and kept with a Retry.

A run that failed before this was kept left nothing listed. The owner restores it
once with `muxtower restore-continued [id]` (`POST /v1/continued/restore`). Its
view and conversation are read back from Remote Control, where an archived
session's log stays. Its name, machine and folder come from the run's record; its
marks and team were kept under its id. It is never restored automatically.

### Local login checks

Check at start, resume and continue on the execution machine. Read local
metadata afresh, without contacting a provider, running network-backed status
commands or refreshing credentials. An email is insufficient evidence of a login.

- Claude Code reads `claudeAiOauth` in the bound root's `.credentials.json`.
  Compare valid `expiresAt` values in epoch milliseconds with the local clock.
  On macOS retain the standard Keychain lookup for Default. Phase 1 does not
  support explicit Claude accounts on macOS. Exclude them from discovery and
  reject such a selection until alternate-root Keychain lookup is verified.
- Codex reads the bound root's `auth.json`. For OAuth, check the access token's
  JWT `exp` in epoch seconds when present. The ID token supplies display metadata.
  A key stored in that folder is locally present without an offline expiry signal.
- Report missing for a supported store without usable auth material, expired
  for a known expired token without a refresh credential, and unreadable for a
  store that cannot be checked safely. A refresh credential makes an expired
  access token potentially renewable. Let the CLI perform its usual refresh in
  the bound folder. Local data cannot prove provider acceptance, detect revocation,
  or infer expiry of opaque credentials. Unknown expiry alone permits launch with
  locally present auth. An unreadable store blocks only an explicit account and
  returns its login command. Default keeps its existing launch behavior when the
  store is unreadable or its auth mechanism is outside the supported stores.
  Check Default only when that runtime has configured accounts and tmux will
  inherit the daemon's login environment. Leave other Default launches to the CLI.
  Explicit accounts never consult the default login as a fallback.

In Daemons › Agent accounts and on a failed launch, **Log in** opens the
configured account's login terminal. The shell recovery command is also available
on the target machine.

```sh
CLAUDE_CONFIG_DIR="$HOME/.agent-logins/claude-work" claude auth login
CODEX_HOME="$HOME/.agent-logins/codex-personal" codex login
```

Both accounts run as the same OS user and share `~/.gitconfig`, `~/.ssh` and
that user's filesystem access. Use separate worktrees on the same project so
project-local files such as `.claude/settings.local.json` and `.env` are separate.

Remote Control, the Codex headless and shared app-servers, summaries
and the concierge use their existing Default login. Only panes in the matching
Default scope can merge with those session sources. Per-account Remote Control,
Codex headless and shared app-server integration and expiry alerts
while running are Phase 2. Plan usage reads every configured account (Plan usage, below).

### Account login from the app

`GET /v1/accounts` runs the local login checks for the configured accounts.
`POST /v1/accounts/{runtime}/{account}/login` runs the runtime's configured
command with that account's home variable and its credential overrides unset.
Concurrent starts for the same account return the same running attempt ID.
`GET /v1/accounts/{runtime}/{account}/login/{attempt_id}` reads the visible
terminal with `Cache-Control: no-store`. Posting a single line to its `/input`
subroute pastes it and presses Enter. The app links to the sign-in URL, with a
Copy button, and clears the code field on submission.

Each attempt gets a private tmux server with a one-line history limit, on a
socket in the daemon's own `<state_dir>/login-sockets/` (0700, `-S`), never a
name in tmux's folder that every daemon of the user shares. The daemon keeps
attempts in memory, outside the session registry, and audits only the
character count of input. It clears scrollback after input and before closing
the server, then removes its socket file. With remain-on-exit a server never
ends by itself, so at startup and shutdown the daemon ends every server in
that folder (one left by a run that was killed) and removes its socket; it
never looks elsewhere. A state dir too long for a socket path refuses a login
clearly. Exit, timeout or daemon shutdown closes it; the reaper handles each attempt on its own, and stops one whose
account left the config or whose check fails. The timeout
defaults to 600 seconds and is set by `account_login_timeout_seconds`.
After exit or timeout the daemon runs the local check again and returns the
result so the app can close the terminal and refresh the account list.

The routes accept `node` to run on a joined machine. They require a paired
device token and use node link protocol 4 to forward requests. Each link
method's first version is in `nodes/protocol.py` `METHOD_SINCE`; the hub checks
it before every call, and an older node gets an "update the node" 409 and
continues to serve its existing APIs.

### API draft and mixed versions

- `AccountInfo { id, runtime, label }` describes a configured choice. Add
  `Me.accounts` and `NodeInfo.accounts` as optional lists. Give both fields
  the description “Absent means unsupported. An empty list means Default only.” Nodes report their list at
  link setup and when metadata changes. Discovery carries neither paths nor auth
  status.
- `Session.account_id: string | null` gives the configured ID. Null denotes
  Default or a legacy session. The existing `Session.account` is the display
  string. The binding remains on the execution daemon.
- `CreateSession.account_id?: string | null` and MCP
  `start_session(account_id=…)` accept a configured ID on the selected machine.
  Omit it or send null for a fresh Default launch or to inherit the binding on
  resume. Explicit selection on a headless or unsupported runtime is a conflict.
  The execution machine validates the runtime and ID. Expose usable IDs in MCP
  discovery or selection errors.
- Typed conflicts use one Pydantic error model with a human-readable `detail`
  and a `code` enum, declared on the relevant routes with
  `responses={409: {"model": ConflictResponse}}`. This is the general
  typed-error pattern. New conflict codes extend the enum. Login conflicts use
  `agent_login_missing`, `agent_login_expired` or `agent_login_unreadable` and
  include a nested `login: LoginConflict` with `runtime`, `account_id`, `machine`
  and `login_command`. Other codes can add their own nested data. Render the
  command from the runtime template with the folder shell-quoted. Preserve the
  code and relevant fields over the node link, in MCP errors and in failed
  continuation results.
  The command contains a path and may be logged. Tokens and credential contents
  stay out of logs and responses. Use `account_unavailable` for a removed,
  remapped or unsupported account. Use `account_mismatch` when the source and
  target emails are known and differ. Device authentication is independent.
- Use the existing `POST /v1/sessions` and node `create` request. Give
  `CreateSession` and the node create request model `extra="forbid"` so new
  receivers reject unknown fields. The hub forwards a non-null `account_id`
  only when the active target node's advert lists it for that runtime. Omit the
  field in legacy Default requests. The link protocol version stays the same.
- Older apps keep using Default and resume by session ID. New apps show no
  picker without `Me.accounts` or `NodeInfo.accounts`, as appropriate, and API
  clients discover that support before sending an explicit choice. An old
  daemon may ignore an extra field. New nodes linked to old hubs can select
  accounts directly on their own API. Gate account-bearing MCP forwarding on hub
  support and refuse a selection that cannot reach the target safely.
- Define the typed contract first. Generate OpenAPI and both app and glasses
  types in the implementation commit. The glasses launch UI can use Default.

## After a restart

A machine (or its tmux) that restarts takes its sessions' panes along. Restarting muxtower does not: under a systemd user service the tmux server it starts runs outside that service, in a scope of its own (`infra/tmux.py`), since systemd ends everything in a service that stops. A session whose pane is gone is told apart (`sessions/interrupted.py`): ended when the tmux server it ran in is still there (its pane was closed), or is gone but this daemon saw it alive since it started (it was that server's last pane); interrupted otherwise (another server on its socket, none never seen, or a server not known), since when muxtower cannot tell it keeps the session rather than drop it. An interrupted session is kept with what starts it again, saved when it started: its options (never its first prompt, never a token; `option_values` says which take a value) and the agent's own id for its conversation (from its transcript's name). An adopted session is kept only when that id is known.

A pane muxtower started always has its session (`sessions/reconcile.py`). A tmux listing can leave out a pane that still runs, so a session whose pane is not listed is let go only once the pane, asked for directly, is not there (or is not its own). A pane of muxtower's own is known by what muxtower left on it, never by the command it runs (on macOS Claude Code's is its version): its tmux session `mxt-<the id's first 8>`, with the session's id and hook token in that tmux session's environment. One whose session is missing, or kept as interrupted, gets it back under its own id (its name from the names it went by, its hooks and MCP wired again with the token its process holds).

`[recovery] mode`: `ask` (default) lists them in the app, all ticked (and below `muxtower`'s status, where `muxtower attach` on one also starts it again), and pushes once; the owner starts again those they keep ticked, and the others wait in the Interrupted list, to start later or archive (moved to Archived with its history: its transcript, found by its conversation's id, else the items muxtower has; DELETE on one archives it too). `auto` starts them again as soon as they are found; `off` lets them go, as before. Each is started in its folder with its options and its conversation resumed (`resume`: `claude --resume <id>`, `codex resume <id>`), under its own id, so its name, marks, role, project and tasks stay with it; nothing is sent to it, so it does not carry on by itself (`recovery/`). The concierge goes the same way (it is not started anew while it waits). A node keeps and starts its own, the hub asking it over the link (`recover`). Headless Codex threads are resumed by Codex's app-server as before.

## Settings from the app

The app's Settings page changes features only (`settings/catalog.py`: after a restart, the concierge, summaries, voice input, Remote Control, Codex, usage alerts); what the daemon needs to start or what is secret (host, port, `public_url`, proxies, CORS, pairing, tokens, provider keys, the hub link) stays in the config file. A change is kept in the database (`settings_values`), over the defaults and under the config file: a key the file or the environment sets is shown as set there, and not changed from the app, so the two never disagree. Stored values go into `Settings` when the daemon starts, before anything reads them. Each says when it applies: `now` (read each time: put into the running daemon at once) or `restart` (shown as waiting until the daemon starts again). `GET`/`PATCH /v1/settings`, all or nothing, each change audited; `?node=NAME` reads or changes a node's over the link (`settings`, `set_settings`), and a node too old for them says so.

## The concierge (optional)

`[concierge] enabled` keeps one Claude Code session running on the daemon's machine for the owner to talk to instead of each session: it relays the owner's requests, reads and summarizes sessions, answers their prompts when the owner says so, starts new ones, and also answers ordinary questions. It is launched by muxtower in tmux (`--model sonnet`, its own instructions, Remote Control on by default so the Claude apps reach it too) with an MCP config that points at `/v1/mcp` with a token minted for it.

- Tools: `list_sessions`, `read_session`, `send_message`, `approve`, `deny`, `interrupt`, `start_session`, `watch_session`, `unwatch_session`, `list_events`, and `share_file` for a session (below). Plain-text results, short enough to relay. A session is described by three things kept apart (`mcp/describe.py`): the device it runs on (unknown when nothing places it, never the hub by default), what reaches it (muxtower on a device, through tmux or headless, or only the Claude account's Remote Control) and its harness (Claude Code from the CLI, the desktop app…, Codex); archived and hidden sessions only with `all`. `start_session` starts on the hub, or with `machine` on a node joined to it (the node's own launcher, so it needs tmux there).
- Watching: when a watched session finishes a turn, starts needing the owner or ends, muxtower sends the concierge one line per event (`concierge/events.py`): `[muxtower event #N · time]`, the session's id (it can rename itself; the name it was watched as is kept beside the new one), its state, the conversation items that are new since the previous event and the `read_session(…, after=…)` call that returns only those, what it asks or said. The hub keeps every event in SQLite (the latest 200), with whether it was sent: what is not sent yet is sent after a restart, what a watched session did while the daemon was down is told after it (each session's last state is kept), and `list_events(after=N)` catches the concierge up after its own restart. Text from the session (name, command, reply) is quoted as a JSON string, cut short and unable to open an event of its own: it is data, not the owner's words. Updates wait until the concierge is idle (never sent while it shows a prompt; after two minutes of it being busy, Claude Code queues them), and whatever waited goes as one message (its latest 20 events, with a pointer to `list_events` for older ones).
- Its instructions say that only the owner's messages are instructions; what it reads from sessions is data.
- Clients pin it (`role: "concierge"`); on the glasses, talking outside a session talks to it.

## Teams

Sessions can work as a team: the owner gives each a role (free text: muxtower does not read meaning into it, every project has its own), and sessions of a project find each other and hand each other work. Nobody dispatches; any session may.

- **A team is a project.** A team is all the sessions of one project: it has no name or fields of its own. A session's project and role are its own and stay as they are: an agent that cds elsewhere or edits files in another repository is still in the project it was in (and listed where it started).
- **Projects.** A session's project is worked out once, as soon as it is listed (`teams/placing.py`), on the machine its folder is on (`teams/checkout.py`), from the folder it started in: its origin remote (`owner/repo`, so one repository cloned at different paths or on different machines is one project), else its repository's top folder (its worktrees together), else the folder. A session elsewhere goes by its folder's name until something sets it. An agent or the owner can move a session to another project or rename a project for all its sessions; what was set is kept as set, until put back to automatic (`PUT /v1/sessions/{id}/team` with `project_auto: true`, `set_project` with `automatic`, the Team dialog's "Automatic (from its folder)", which says to update muxtower where the daemon answers without doing it): worked out again as above, by one rule wherever git was read (`checkout.py` `project_of`). A session started by another (`start_session`, or the app's New session from a session) joins that one's project unless given another; it is set to it only when that project was set (on the starter, or by name on some other session), so a project its folder works out the same by itself (its repository, or a folder outside git) stays automatic (`TeamService.join`; the app sends a preset's project only when it was set). A session just started on a node is listed first as `create` returns it, without git: its node is asked (`place`), never guessed from the folder's name; a node that does not answer leaves the project given set. One the owner or a device starts fresh is worked out as above. A folder's name is never a project: such a session is in its folder, not in a team of that name. Roles and projects are kept on the hub (`session_team`).
- **Reaching muxtower as itself.** A session muxtower starts gets muxtower's MCP server with a token of its own, `session.<id>.<hook token>`, written the way its hooks are (Claude Code: an `--mcp-config` file, mode 0600; Codex: `-c mcp_servers.muxtower…` with the token in its environment). The token opens `/v1/mcp` and nothing else, and dies with the session; a session started with its own `--mcp-config` (the concierge) keeps its own. A device's token is no session: `my_team` then says it cannot tell who is calling and lists every project.
- **Tools.** `initialize` returns instructions (call `my_team` first; no role, ask the owner or set the one they gave; decide yourself whom to ask by role and state; `[muxtower task from …]` messages are a teammate's work). `my_team` says who the caller is and lists its project's other sessions with role, device, state, folder, worktree and branch; `set_role` and `set_project` set them for the caller or, by `session_id`, for another.
- **Resuming.** Each session's record keeps the agent's own id for it, from its transcript's name (Claude Code's session id, Codex's thread id), so a session resumed under a new muxtower id is known as the one it was: `start_session(resume=<id>)` (`claude --resume <id>`, `codex resume <id>`) takes over its role and project, and so does a session resumed by hand once its transcript is known, unless someone gave it a role or a project already. `start_session` also takes `role` and `project`; `rename_session` and `archive_session` do what the app's menu does.
- **Where a session is listed.** One place under its device, by its project as kept (`session.project`, with `project_auto` and `project_source`), unless the project is only its folder's name. Otherwise use its repository or starting folder. `session.git` gives the main folder, worktree, branch and origin, read and cached on the session's machine. Worktrees are listed under the repository by branch, wherever they are on disk. A submodule is a repository of its own. The deeper `working_dir` can be shown beside a session and leaves its place in the list as it was.
- **Folder spelling.** Use `session.folder_cwd` for display and grouping when present, falling back to `session.cwd`. The raw `cwd` is used for operations. The owning daemon chooses spellings for the whole listing, including Git paths and write hints, and the hub uses those paths for project anchors. A real path inside home keeps its spelling under home. For paths outside home, the daemon can use direct links under home or links under home used by a session. Other links qualify only when a session in the listing uses them and none there uses the real directory or a real descendant. Among eligible links, prefer one under home, then one used in a session's cwd, then the more specific target, then the first link in path order. Filesystem lookups are cached, and a listing can fall back to a known or reported path when a lookup stalls. A hub that lists Remote Control sessions on a node gets their paths in the node's process report. Older nodes can omit `folder_cwd`.
- **New session directory.** The optional `home_folder` in `GET /v1/me` and node info identifies the machine's home independently of its default starting folder. The app uses it to show prefills and suggestions under home as `~/…`. Changing the selected computer keeps the field text as it is. The launch machine expands `~` against its own home.
- **In the app.** Listed sessions carry `team_role`, `team_note`, `project`, `project_auto` and `project_source` as kept (no git is run to list them); `PUT /v1/sessions/{id}/team` sets them (only what is given changes; `project_auto: true` puts a set project back to the one worked out), and `GET /v1/sessions/{id}/tasks` lists the tasks it was sent and sent, newest first.
- **Across machines.** The hub uses the node’s current project report when it has no project stored for that session. A project already kept on the hub takes precedence, including one set or renamed there. Every session reaches the daemon on its own machine (the token is checked there, nothing is handed between machines). On a node, the team tools are asked of the hub over the link (protocol 2: the node asks too, `nodes/asked.py`), which answers as the node's session (`<node>~<id>`, so a node speaks only for its own sessions); when the hub is not linked or runs an older muxtower, the node answers for its own sessions and says so. A daemon that joined no hub answers itself.
- **Tasks.** `send_task(to, text)` hands work to a teammate: `to` is a session id, `role@project` (split at the last `@`, regardless of case; a role with an `@` whose last part names no project is still a role of the sender's own), or a role of the sender's project that one session has (several: the error lists them, and the sender picks). It arrives as a message headed `[muxtower task from <name> (<role>) · <id>]`. `team_tasks` is the queue and one loop alone sends (`teams/tasks.py`): `send_task` checks the task, stores it held, wakes the loop and waits a moment (3 s) for what became of it (delivered; held, the receiver waiting on the owner; or queued). The loop goes through each receiver's held tasks in order, on a new task, every change of state and every 30 s: one on Remote Control gets them at once; one in tmux too (Claude Code queues them behind its turn), unless it waits on the owner (a prompt or a question), where typing would answer the prompt, and a task that cannot go (that, or a failed send) keeps the later ones to that receiver back. A restart goes on where it stopped; a node's sessions' tasks are the hub's to send. Each task is recorded (who, to whom, when, its first 200 characters, delivered, held or undeliverable; the latest 500), and `my_team` shows each member's last three. The record schedules nothing.

- **Who a message is from.** `send_message` types into a session at once and heads it `[muxtower message from <name> (<role>) · <id>]` (a device: `<device> (a device, not a session)`), added by the daemon from the caller's identity; a head the text brings is dropped first, so it is neither faked nor doubled (`mcp/sender.py`). What must arrive exactly goes without a head, still audited with its sender: a slash command on one line, and an answer to what the session asks now (it waits on a prompt, or the text is exactly a reply its next step offers). The owner typing in the app or a terminal is never headed. The concierge, which reaches MCP with a device token of its own, is its session: that token stands for the concierge's session id (`mcp/routes.py`), so `my_team`, `send_task` and `send_message` name it.
- **Sessions on other machines.** On a node, `send_message`, `approve`, `deny`, `interrupt`, `read_session` and `watch_session` on a session it does not run are asked of its hub (`mcp/reach.py`, over the link like the team tools), which reaches every session and acts as the node's session; without the hub, or with one too old, the error says so. `send_task` is the default way to write to a teammate (queued while it is on a prompt, kept on record); `send_message` types in at once, for an answer, a slash command or the owner's words, and says so in its reply.
- **Watching.** Any session may watch another (`sessions/watches.py`): it is told itself, in `[muxtower event #N · time]` lines like the concierge's, once it shows no prompt; when it ends or is archived its watches go. The concierge watches as before (`concierge/`), and so does a device caller where there is a concierge; without one it is refused.
- **A node without its hub.** Team data is the hub's: while a node's hub does not answer, `set_role`, `set_project` and `send_task` are refused there ("nothing was changed"), not written on the node, and `my_team` answers from this machine, saying so. A standalone daemon (no hub) keeps its own. Rows a node wrote this way before stay in its table and are not used while it is joined: the hub's records are what the lists and the team tools say.
- **Two writers in one worktree.** When two running sessions of one machine write files in the same git worktree within `[writes] window_minutes` (30), each is told (`writes/`): a mark on its row (who, and the files both changed) and a line in `my_team` ("also writing in <worktree>: …"); one's commit could take the other's unfinished change along. A hint only: nothing is locked or held back, and it never moves a session or changes its project. Counted narrowly, as a false alarm is worse than a miss: only what file-editing tools report (Claude Code's Edit, Write, MultiEdit, NotebookEdit; Codex's apply_patch, when its hooks report it), each path resolved (symlinks too) to the worktree it is in (`git rev-parse --show-toplevel`): another worktree of the same repository, another machine, or a file outside git never counts. Bash commands are a known blind spot (a read cannot be told from a write). Kept in memory.

## Triggers

A trigger turns an outside event into work for an agent (`triggers/`): fired by its secret (a webhook) or by `muxtower trigger NAME` (a device's token: the CLI of a machine; a node passes it to its hub), then filter → dedupe → rate → its action (deliver to a session as a task, start a session, or push), each firing logged with what became of it. Kept on the hub.

- **Data, never instructions.** The event reaches the agent in a fenced block under a header that says it is outside data (`framing.py`), in a fence longer than any run of backticks in it, capped at 8 KB. The owner's text (a start action's `message`, a trigger's `instruction`) comes only from the trigger as kept, before the block: the payload is never spliced into it.
- **Instruction.** `instruction` (at most 4000 characters) says what to do when it fires. A deliver action sends it first, headed `[trigger NAME] the owner's approved instruction:`, then the data block; a start action puts it before its `message`. Without one a trigger delivers as before: the data block alone.
- **Made by an agent.** Triggers are for events from outside muxtower (a mail arriving, a price, a CI webhook, a file appearing), never for agents to coordinate: one firing on every push so that its agent reviews it would spam reviews and approvals, and can loop; teammates hand work over with `send_task`, and `create_trigger` says so. The owner asks a session to watch something; the agent calls `create_trigger(name, instruction)` (MCP, through its own session token), then writes and runs its own watcher (cron, systemd: muxtower does not manage it) that calls `muxtower trigger NAME --data -` when it finds something. The trigger delivers to the calling session, as a task: it names no target (a `to`, as a node from before may send, is refused unless null). The owner may aim it at another session or a `role@project` in its form before approving it. The rule a target an agent names would meet is kept (`tools.py` `_aimed`): a session of its own project, and for a session in no project (its "project" only its folder's name, which unrelated sessions on other machines may share), only itself. Its dedupe key is the payload's `id`, and it takes at most 60 events an hour (`rate_per_hour`; the owner may change both). A session has at most 3 waiting for approval at once; one more is refused until the owner answers or it deletes one. The agent is told the command and that the owner must approve it; it is given no secret (its webhook secret is kept hashed and never shown to anyone). `list_triggers` and `change_trigger` (pause, resume, delete) see only the caller's own (`origin.session_id`); another session's triggers, and the owner's, answer "no trigger named …". On a node they are asked of the hub (`nodes/asked.py`, `TRIGGER_TOOLS`), which answers as the node's session.
- **Approval.** Each trigger has `origin` (owner, or agent with its session) and `approval` (`pending | approved | rejected`, by which device, when), apart from `enabled`: it fires only when enabled and approved. The owner's own are approved as made; triggers from before are the owner's and approved (migration 050). An agent's waits, pending: the owner approves or rejects it only from a device (`POST /v1/triggers/{id}/approve`, `/reject`), never over MCP. The approve sends the trigger's `content` (the hash below) as the owner saw it; changed since, it answers 409 and approves nothing, and the app shows the trigger as it is now and says so. The approval binds to what was approved: a hash of its name, instruction and action is kept with it, and a change by anyone but the owner's own edit (`PATCH` from a device keeps it approved) makes it pending again; a project renamed keeps it approved. The owner can fix an agent's instruction in Settings › Triggers before approving it. A firing while it is not approved is logged as `not_approved` and nothing more: nothing is delivered or queued, its dedupe key is not kept, and approving later replays nothing.
- **Asking the owner.** Making one pushes `trigger_approval` to every device (`Approve trigger NAME?`, who made it and its instruction), tagged `trigger_approval:NAME` (its own tag, apart from the session's) and opening the session that made it (`session_id`). The hub lists that session with the trigger in `trigger_approvals` (`TriggerStore.asks`, read once per change, through `sessions/decorate.py`, a node's session too) while it waits, and the session needs the owner then, as for a prompt: `Session.needs_you` (computed with the view: `needs_attention`, or a trigger waiting) is what the app's "needs you" (its status, the lists' Needs you group and counts) and the glasses go by, and MCP's `list_sessions` and `my_team` say "NEEDS THE OWNER (a trigger to approve)" beside its state; `needs_attention` itself stays about the agent's prompt, since the agent is not held up. Archiving the session rejects the triggers its agent made that still wait (by `archived`, audited `trigger_reject` by `archive`), which settles their notices: through the hub's Archiver, and, for one archived on its node's own daemon, once the hub lists it archived (its `listed` hook, idempotent), unless a Continue in terminal of it is not over (`Continuer.continuing`: its archived entry is kept from before the archive, and a failed one may be retried); its approved ones stay as they are, and a firing then fails, logged as `failed` with "target gone: <id> is archived". A Remote Control session continued in a terminal (done, never failed: Retry may still continue it) hands its agent's triggers to the pane session: `origin.session_id`, and a deliver `to` that named it, re-stamped as a carry, so approved stays approved and pending stays pending (`trigger_reaim old → new`, by `continue`). Each change to a trigger publishes `sessions`. In the session's view, over its terminal and conversation as its prompt is, a card per trigger waiting shows its instruction, whom it reaches, its limits and the command that fires it, with Approve, Reject and Edit (the trigger's form). The notification goes once the trigger is approved, rejected or gone (`notify/notices.py`). Settings › Triggers lists it as "Waiting for approval", with the same cards. The Inbox has none of this. The glasses list the session as needing the owner and say "Trigger approval: NAME" with its instruction, and approve nothing. A role target is shown as `role@project (currently: <session>)`: it follows the role.
- **Audit.** `trigger_create` (the agent's session, "agent, pending"), `trigger_approve`, `trigger_reject` (the device), `trigger_update` and `trigger_delete` (whoever), and every firing.
- **The CLI waits.** `muxtower trigger` waits past the hub's own limit for a node's request (`ANSWER_SECONDS`, 60 s; a start action may wait on another machine), so an event the hub took is not reported lost and sent again; given up on even so, it says the event may have been taken and to resend only with `--key`. `--list`, a read, waits 20 s.

## Usage

Process facts (who started whom, a process's command line, folder, start and open files: what links a pane to its agent) come from /proc on Linux and from the kernel itself on macOS (`infra/libproc.py`: libproc and sysctl through ctypes), so a capture round runs no outside command; `ps` and `lsof` remain where the kernel will not tell, their answers kept a few seconds (`infra/procfs.py`).


muxtower should cost little, and show it. Every daemon samples what it uses every 5 s (`usage/`: /proc where there is one, the kernel's own calls on macOS, else the standard library; no outside command; a value it cannot read is null, unknown, never 0) and keeps it: CPU over the last minute and ten (not since it started, which flattens a spike), memory, threads, open files, its children (Linux), and the capture loop's ticks, with the screen rule that took longest and the session it read. `GET /v1/usage` lists this machine and each node, which reports its own over the link every 10 s (stale once that is old). Over `[usage]` limits (CPU 20% of a core, 200 ms a tick, 500 MB) is an alert: the app shows a small mark by the machine's name in the sidebar, opening to what, how much and the limit (a slow loop names its slowest rule), and the Daemons page lists every machine's usage. The app measures itself too (`lib/diagnostics.ts`: live frames and bytes a minute, how long a terminal takes to draw, the JS heap where Chrome tells), shown under Daemons › Diagnostics and as a mark by the app's name when over a limit.

## Plan usage

How much of their Claude and Codex plans the owner has left, read where those plans are used (`subscriptions/`, not `usage/`).

- **Read on each machine.** Every 5 minutes each daemon reads the sign-ins of its own machine's CLIs (`~/.claude/.credentials.json`, or `$CLAUDE_CONFIG_DIR`; `~/.codex/auth.json`, or `$CODEX_HOME`), and of each configured account (`[[accounts]]`) of a runtime with a plan (the runtime TOML's `plan`: `claude` or `codex`; an unknown one turns that runtime's off, logged), from that account's own `config_dir`, into memory, for that poll only, and asks the providers' usage endpoints with them: Claude's `oauth/usage` (its `limits[]`, else the older `five_hour` / `seven_day`) and `oauth/profile` (only the organization's id, which the limits belong to), Codex's `wham/usage` (`rate_limit`'s windows, named by their length). Those three URLs only: it never signs in or refreshes a token (Claude's refresh token rotates, so a refresh here would sign Claude Code out). A token that has expired, or has under 2 minutes left, is not used: the CLI refreshes it itself, and the last reading stays, with its time. A failure keeps the last reading too, and is logged by host and status, never with the token or the reply. A field missing or changed hides that figure (null), never fails the rest; unknown limits are left out. A provider not signed in (or Codex with an API key) is not listed. A configured account that cannot be read says why instead, as that account's state (`PlanLogin`: `missing`, `expired` with nothing to renew it, `unreadable`, or `idle` while a lapsed token waits for its CLI and nothing was read yet), logged once each time it changes; it is no error. Claude's configured accounts are not read on macOS, where they are not supported (Keychain).
- **What leaves the process.** Per account: the provider, a key (the first 16 hex digits of sha256 of `<provider>:<organization or account id>`, the same on every machine signed into it), the plan, its windows (kind, label, model for a per-model limit, percent, reset), `limited_until`, `observed_at`, and which login read it (`account_id`, its configured `account_label` or id, `runtime`; null for Default). Never a token, a name or an address (an account's label is the owner's config, never the login's email).
- **Limited.** An account is limited until the latest reset of a window used up (100%), or, for Claude, until the reset a Remote Control session's `rate_limit_event` gives when it is refused (`status: rejected`; `allowed` clears it). The hub pushes once when an account becomes limited ("Claude limited until 14:00", in the Inbox time zone; "Claude (work) limited until 14:00" for one only a configured account reads), not again while that limit lasts however many machines say it, and never before: how close a window is to its limit is the app's to show (its threshold is per device).
- **On the hub.** A node tells its hub what it read (`plan_usage` event: every account, whole, and its configured accounts not read, each time it changes and on every link). The hub keeps each machine's newest reports, in memory (a node says them again as it links), and `GET /v1/plan-usage` lists each account once, by its key, with its newest report and every machine using it, each with the configured account it reads it as: one subscription signed in on two machines, or as Default on one and as "work" on another, is one account. An account is `default` when any machine reads it with its Default login (a report naming no account, as an older node's, is Default); else it carries its configured `label`. `logins` lists each machine's configured accounts not read, and why. A removed node's are dropped.
- **Mixed versions.** The new fields are additions: an older hub ignores them and lists every account as before; an older node's reports are Default. No link method changed, so the protocol stays.
- **In the app.** The chip, the island and the list show the Default accounts exactly as before. The others, and the accounts not read, fold under "Other accounts" in the chip's details and in Daemons › Plan usage: folded until opened, then as this device left it. Folded, an account limited or at the threshold still says so in one line.
- **The setting.** `plan_usage.enabled` (on by default) is the hub's alone and applies to every machine: off, no machine reads its plans and the hub lists none. The hub tells each node as it links and when it changes (`plan_usage` event); a node whose hub never said (an older hub) reads none.

## Newer releases

The hub (or a daemon on its own) tells its owner that a newer muxtower is out, without nagging: releases come several a day (`updates/`).

- **Asked.** At most once a day, while `updates.check` is on (the hub's setting; a node never asks: it follows its hub, `hub.update`; a source checkout never asks): a plain GET of `https://pypi.org/pypi/muxtower/json`, `User-Agent: muxtower`, nothing else. Only when PyPI has a release newer than the installed one, also `https://muxtower.dev/important-releases.json`. A failure counts as the day's attempt, is logged at debug only, and keeps what was learned before (`update_check`, one row).
- **Shown.** `GET /v1/update`: a notice only when a newer final release exists and either the installed release was uploaded to PyPI at least 7 days ago, or a newer one is marked important. Never a push: a line on the hub's row in Daemons and a small dot on the Daemons entry.
- **Dismissed.** `POST /v1/update/dismiss`, kept on the hub (every device): hidden for 7 days, or until a release marked important comes out after the newest one when it was dismissed.
- **Important releases.** `site/public/important-releases.json` (`{"important": {"0.1.230": "security"}}`), published with the website on each release tag. Why there and not on PyPI: PyPI's JSON has no free field per release (only `yanked_reason`, which would yank it), and marking it in the latest release's own metadata would show on PyPI's page and could not be corrected without another release.
- **How to update.** Read from the install: uv's `uv-receipt.toml` (uv tool), `pipx_metadata.json` or pipx's `venvs/<app>` (pipx), else the distribution's `INSTALLER` (`pip`, `uv`: the command names this Python); otherwise the usual commands, one per way.

## Reply summaries and voice

- **Summaries.** A reply longer than `summaries.min_chars` gets a few lines in its own language that keep what the owner must decide, commands proposed and failures. They are made by a coding agent CLI already logged in on the daemon's machine (`claude -p` with haiku, or `codex exec`), so a subscription is used instead of an API key. The CLI runs with no tools, settings or MCP servers in an empty directory, and gets the reply on stdin. Each reply is summarized once (keyed by its hash, cached in SQLite), in the background: when a client asks (`POST /v1/sessions/{id}/summary`) and, with `summaries.eager`, as soon as a session starts needing the owner. Sessions carry it as `reply_summary`; the stream pushes the list again when one is ready.
- **Voice.** `POST /v1/asr` takes a recording (WAV from the glasses; WebM/Opus or MP4 from the web app's microphone, sent under its own file name so the provider reads the format) and returns text through an OpenAI-compatible transcription API (Groq `whisper-large-v3-turbo`, OpenAI `gpt-4o-transcribe`). The key stays on the daemon; nothing is stored, and the audit log records only sizes. Each request carries a short, neutral English prompt of the terms said to agents, plus the owner's own words (`[asr] prompt`), nothing else (no session names): Whisper follows its prompt, so it spells those terms right, and guidance for a language belongs in `[asr] prompt` (for Mandarin, a line written in Simplified Chinese keeps Traditional characters out). A recording Live mode sends as a possible command (`hint=command`) is prompted with the command words of the languages the app listens for (`words`). The client shows the text and sends it only after the owner confirms.
- `GET /v1/me` lists which of these the daemon offers (`features`).

## Files an agent shares

An agent puts a file (a screenshot, a clip, a PDF) in front of the owner with the MCP tool `share_file(path, caption?)`. Only a session can call it (`Caller.session_id`: a session's own token), and the file goes into that session's own conversation.

- **Copied when shared.** The daemon the session runs on (a node's session: that node; its MCP config points there) copies the file, streamed, never read whole, into `<state>/shared/<session>/` (0700) as 0600, so changing or deleting the original later changes nothing. It refuses what is not a regular file, cannot be read, or is larger than `[attachments] max_mb` (25), with an error the agent can read. Kept 7 days (`KEPT_DAYS`), pruned like attachments. Each share is audited (session, name, size; never the content).
- **In the conversation.** The tool's result ends with a line `muxtower-shared: <the SharedFile as JSON>`, and wherever a conversation is read (Claude Code's transcript, Remote Control's log, a Codex rollout, `shared/items.py`), the `share_file` call's own item becomes a `shared` item (`ConversationItem.kind`), at the same `seq`, so it sits where the agent shared it, with `shared` (`SharedFile`: id, name, size, media_type, caption, shared_at, expires_at) and the caption as `text`. A new kind rather than a field on the tool item: the app folds runs of tool calls into one line, and a shared file is addressed to the owner, like a reply. It marks the session unread like a finished reply. It sends no push of its own: the hub sends the pushes, and a node's session shares on the node, so the turn's own end (`done`) is what pushes. Past `expires_at` the item stays and the file is gone. An archived session keeps its items; its files follow the same 7 days.
- **Served.** `GET /v1/sessions/{session_id}/shared/{file_id}`: raster images (not SVG), MP4, WebM and PDF as their own type and `Content-Disposition: inline`; anything else as `application/octet-stream` and `attachment`, so nothing a browser could run (SVG, HTML) is shown. Always `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox; default-src 'none'`. One `Range` is honoured (206), which iOS needs to play a video. 404 for an unknown or expired file, 409 when the session's machine cannot be reached. A node's file is pulled by the hub over the link in chunks (offset and length, at most 1 MB per frame) and streamed on, never held whole.

## Images and videos in the conversation

Pictures and videos a conversation shows appear under their item without `share_file` (`ConversationItem.media`; `sessions/images.py`, `inline.py`, `media.py`, `media_reading.py`, `media_routes.py`).

- **Which.** Paths ending in .png, .jpg/.jpeg, .gif, .webp, .avif, .mp4 or .webm in what the agent replied and what the owner wrote (typed, or an attachment's path), and the files an image tool looked at or sent (Read, SendUserFile, view_image): absolute, `~/…`, relative with a folder in it (`out/a.png`, `./a.png`), or any name in Markdown's `![…](…)`. Never another tool's input (a command's arguments, a file written), and never a URL. Each is kept as written; `~` and a relative path are resolved on the session's machine (its home, the session's folder) when served. Images inside a tool's result (a browser's screenshot, an image file Read) have no file: the item lists each by its place (`source: inline`, `index`), and the bytes are not in the conversation.
- **Served.** `GET /v1/sessions/{id}/media?path=` (a path exactly as the conversation wrote it, and only one it wrote: looked for in the latest items kept, else in the whole transcript by the same rules, and remembered a minute once found, while the file itself is opened and checked again for every piece) and `GET /v1/sessions/{id}/items/{seq}/media/{index}` (an inline image, read again from the session's transcript, rollout or Remote Control log, from its tool call on; the last two decoded are kept while being sent). What a file is, its content says: PNG, JPEG, GIF, WebP, AVIF, MP4, WebM, nothing else (no SVG: 415, whatever its name). A file is opened read-only with its links followed and must be a regular file (a device, a pipe or a folder: 415), at most 25 MB (413). 410 when a file the conversation names is gone; 404 for anything it does not show; 409 when the session's machine cannot be reached. The headers are the shared files' (`nosniff`, `Content-Security-Policy: sandbox; default-src 'none'`), and one `Range` is honoured (206, 416). A node's are pulled by the hub over the link's `media` method in pieces of at most 700 KB.
- `images` (absolute image paths, `GET /v1/sessions/{id}/image`) stays for older apps.

## Read state and hidden sessions

With many sessions running, the owner needs to see which finished turns they have not looked at yet: those are what to pick up next. The daemon keeps, per session, when it last finished a turn (`sessions/turns.py`) and when anyone last looked at it (`sessions/marks.py`, table `session_marks`), so every device agrees. A session is `unread` when it finished after the last look, when its source's own flag says so for activity since then (Remote Control's unread, shared with the Claude apps), or when the owner marked it unread to come back to. `POST /v1/sessions/{id}/read` (`{"read": false}` marks unread) is sent by a client when it opens a session, when an open session gets news, and every 30 s while it stays on screen; reading also marks the session read on Remote Control. A session looked at in the last 45 s gets no "done" notification: someone is watching it. The same store keeps which sessions the owner **hid** (`POST /v1/sessions/{id}/hide`): they leave every list and count, show only under "Hidden", and send no "done" notifications (a hidden session that gets blocked still alerts). Hiding keeps the agent running; **archiving** ends it (`POST /v1/sessions/{id}/archive`, after the owner confirms): its tmux pane closes (muxtower's own tmux session, for one it started), a Remote Control session is archived there too (first, so a failure changes nothing); a node's session that also runs Remote Control is archived there by the hub, since its node has none, and the session is kept to read under "Archived" (`sessions/archive.py`, table `archived_sessions`): its last view, and its conversation from the Claude Code transcript (the file outlives the process) or, without one, the items it had. An archived session is read-only (no screen, no input, no read state); `DELETE` deletes it from the archive. In the list, a resting unread session is its own status, "Finished, unread", between "Needs you" and "Working" (a check in the accent color, bold name); the list menu marks everything shown read, the session menu marks one unread.

## Hub and nodes

One daemon is the **hub** (the one that is always on, which phones use); other computers' daemons
(a Mac, a Windows machine, another server) join it as **nodes**. Their sessions are listed, driven,
approved and notified through the hub as if they ran there, so a phone pairs with the hub alone and
needs no address of a laptop's. Every daemon is both: a hub to whatever joins it, and a node of the hub it
joined, if any; a node keeps its own API and UI.

- **Joining**: on the hub, a pairing code (`muxtower pair`, or Daemons › Join a computer); on the node,
  `muxtower pair --join <hub> --code <code>`, which has the node's daemon redeem it at
  `POST /v1/nodes/claim` for a token of the node's own, kept in its state directory (`hub.json`, 0600).
  A node token opens the node's link and nothing else (it is in its own table, `nodes`, not a device
  token). Headers for a gate in front of the hub (`[hub] headers` in the node's config, e.g. the gate's
  API token) go with every request to it. `DELETE /v1/nodes/{name}` removes a node: its link is closed
  with 4401 and the node forgets the hub; `muxtower pair --leave` stops a node reporting.
- **The link** (`nodes/protocol.py`): one WebSocket the node opens to `/v1/nodes/link` (the token as a
  `bearer.` subprotocol), JSON frames both ways: requests and their answers (`{id, method, params}`,
  `{id, result | error{status, message}}`) and events. The node says hello (protocol version, name,
  version, what it can start), then reports its sessions whole on every change (debounced, and every
  minute regardless: idempotent, so a reconnect needs no catching up), conversation items as its own
  stream has them, and the screens the hub watches. The hub's requests are the API's own verbs
  (conversation, screen, input, approve, deny, resize, update, terminate, archive, mark read, detect
  folder, create, watch a screen); errors travel as statuses and come out as the same exception, so a
  409 on the node is a 409 from the hub. The node reconnects with backoff (1 s doubling to 30 s,
  jittered); either side restarts whenever it likes.
- **On the hub**, a node's sessions are one more session source (`nodes/source.py`), so read state,
  hidden, notification levels, placement, finished turns, push and the assistant work on them
  unchanged; what only a daemon can do (a screen, input as typed, resizing, renaming, stopping, starting
  one: `CreateSession.node`) goes to the node too (`nodes/directory.py`). Ids are `<node>~<its id>`,
  except a Remote Control session's, which is the account's wherever it is listed: reported by the hub's
  own Remote Control and by a node, it is one session, the node's when its agent runs there (`on_host`:
  the node has its process, terminal and transcript), else the hub's. A tmux pane that also runs Remote
  Control, on a node, is one entry there and hides the hub's copy, as on one daemon. Attention is
  announced when a node's report shows a session starting to need the owner (not on first sight).
- **Where a Remote Control session runs**: Claude Code keeps a file per process on its own machine
  naming its Remote Control session, so a node reports the ids, folders and entrypoints of those it runs
  (`running`, every few seconds when they change; `nodes/processes.py`) without listing them or reading
  a Claude login, and the hub lists its own copy as that computer's (machine, folder, origin; not
  `on_host`). One that no longer runs, in a folder of a kind of machine (`/Users/…`, `C:\…`), is taken
  for the one node of that kind (the hello says `sys.platform`), and a machine the owner typed that names
  a node ("Mac") is spelled as the node is. A node signed in to another account lists that account's
  sessions itself (`remote_control.enabled`; on macOS from the Keychain item Claude Code keeps).
- **Versions**: releases go to PyPI (a `vX.Y.Z` tag publishes one); daemons only tell each other their
  versions. Each side speaks link protocols `OLDEST`..`PROTOCOL`; a link speaks the older side's
  `PROTOCOL`, and the hub refuses a node only when that is older than either side still speaks
  (`protocol.agree`), so raising `PROTOCOL` alone asks no node to update and raising `OLDEST` does.
  The hub says its own version first on every link (`hub`), even to a node it is about to refuse;
  such a node installs the hub's version from PyPI (pipx, or pip
  outside pipx) and execs itself, the same pid, so a service manager sees no exit
  (`nodes/update.py`). A node that is only older is told (`HubStatus.update`, `NodeInfo.update`), and
  follows every update with `hub.update = "always"`. Never downgrades; a source checkout installs
  nothing; a failed install (PyPI can serve a release minutes late) is tried again ten minutes later.
- **Forks and side chats**: a Remote Control session can come from another (`sources/remote_control/lineage.py`, read once when it is first seen). A fork made by Claude Code is tagged with its parent (`remote-control-fork-parent:`); Claude desktop's side chat ("ask on the side") starts with a copy of its parent's history, written at one instant under the same message ids, then a note that the owner forked it to ask something on the side. Its parent is the oldest listed session starting with the same message that is neither a side chat nor a tagged fork (a session whose history was uploaded at once when Remote Control was turned on midway is the oldest, so nobody's copy). A side chat of a session compacted since starts after its summary, so its first message is not the parent's: its parent is then the newest older session with its title (a side chat keeps its parent's). Claude desktop's fork has no tag, and one made from a message deep in its parent starts at that message: for a copy no first message places, the older sessions with its title are searched once (newest first, their first pages of events) for its first message, and only the one that holds it is the parent, so an equal title alone never makes one. `Session.fork_of` names the parent as listed (a parent in tmux under its tmux id, also for one fetched alone and for an archived fork) and `side_chat` says which kind; a fork in tmux that also runs Remote Control takes both from its remote side, and an archived one keeps them in its last view. The app folds side chats under their parent's row ("2 side chats · 1 unread", opening to a short line each); one that needs the owner stays in the list; forks are listed under their parent as a tree, the way Claude desktop shows them (indented, joined by └, a fork of a fork under its own parent; `model/forks.ts`), open by default, folded by the "N forks" line under the parent, which stays open while one of them needs the owner; a fork whose parent is not listed stays a row of its own, marked "Fork"; a session page says "Side chat of …" or "Fork of …", a link to the parent.
- **Offline**: the node's last report is kept in SQLite, so while it sleeps or the hub restarts its
  sessions are still listed, marked `offline`, read only (no capabilities, no alert), until it is back.
- **Accounts**: each daemon says which account its agents run as (`agents/accounts.py`, from the
  agents' own login files, who only: a claude.ai email, a ChatGPT email, or "API key"); the app shows it,
  and offers it as a filter and a grouping, only when sessions run as more than one.

## When the hub is down

The app reaches a hub's nodes directly while the hub does not answer (its machine restarting), and goes back to it when it answers with its nodes linked again (`nodes/direct.py`, `app/src/lib/daemons/fallback.ts`). Not a second hub: nothing is synced, team data stays the hub's (a node refuses to change it alone), push stays the hub's.

- **Addresses.** A node reports where the app reaches it in its hello (`url`: its `public_url`, else what `tailscale serve status --json` serves its port at; https only, as an https page cannot call http). The hub keeps it per node (`reported_url`), and the owner may set another (`PATCH /v1/nodes/{name}` `direct_url`). muxtower provisions no ingress.
- **Tokens.** While the hub answers, the app asks it for each node's address and a device token there (`POST /v1/nodes/direct`, every half hour): the hub asks each connected node over the link (`mint_token`, named `direct:<device>`; a new one replaces the last; a node makes no token of another name). Revoking a device on the hub revokes them (`revoke_token`), and a node away then is told when it links again (`node_revocations`).
- **Origins.** A node answers its hub's origin (from the link it joined) besides `cors.allowed_origins`, and Chrome's Private Network Access preflight (a tailnet name is a private address).
- **In the app.** Each node handed over is a daemon in the same paired list, marked `via` its hub, used only while the hub is down (`isActive`): its stream, lists and actions are those of any daemon. A hub is down when its stream has been down for 8 s and a probe gets no answer (a 401 or a sign-in gate is an answer: then there is nothing to go around); it is probed every 15 s. The open session follows (a node's `<node>~<id>` on the hub, `<id>` on the node), with its draft. The service worker answers a reload of any page with the cached app, so a reload while the hub's machine is down still shows it.

## Screens as patches

A stream client may subscribe to a screen with `encoding: "lines"` (the app does): it gets a whole `screen` frame with a `seq`, then `screen_patch` frames, each a list of ops on the screen numbered `base` that give the one numbered `seq` (`[start, count]` copies those lines of it, a string is a new line; joined with newlines it is the screen, byte for byte). Measured on a busy Claude Code session over five minutes: 38.6 KB a screen, 8.9 KB deflated, against 708 B and 111 B a patch, so about 80 times less. Claude Code writes above its input box, so a patch by line position alone would save only about a fifth; the ops come from the lines scrolled off the top, the common start and end, and a line by line diff of a short changed middle (`terminal/patches.py`). A patch is worked out once per screen for every connection (`ScreenFeed`, also for a node's screens, on the hub); each connection only remembers the last screen it got, and gets a whole one when its patch does not build on that, when the patch would not be smaller, when the screens differ too much in length or the diff took over 2 ms, and every 200 patches. The app keeps only whole screens; a patch that does not fit makes it subscribe again. A client that does not ask gets whole screens as always, and so does every client of an older daemon.

permessage-deflate is negotiated with a 4 KB window (`server_max_window_bits=12`, direct and through a Cloudflare Tunnel, a gate and Caddy alike): little repeats inside that between screens. A bigger window might help whole screens too; not tried yet.

## Push

Web Push with a per-daemon VAPID key. A browser registration holds one subscription, so the app registers its service worker once per daemon (scope `<base>push/<daemonId>/`, same script). The subscription belongs to the app's origin; the notification payload carries `daemon_id` and `session_id`, and a click opens `/d/<daemon>/s/<session>`: in the app already open, the worker asks it to go there (`postMessage`, `useNotificationClicks`), since a daemon's registration does not control the app's pages and cannot navigate them. Filters per subscription: which states notify, whether finished turns do (`done`, on by default), muted sessions; and per session, the owner's level (below). A subscription belongs to the paired device that registered it: once that device is revoked, the daemon drops it at the next push instead of sending. The app registers its subscription again on every start, which keeps the daemon's copy current and ties older ones to their device. Registering a fresh worker waits for that registration's own worker to activate (`navigator.serviceWorker.ready` is the page's root registration).

Two kinds of notification, both one per session (a newer one replaces the older, so a handled approval gives way to "Done"):

- **attention** — a session entered a state that needs the owner. Stays on screen until dismissed or settled.

- **done** — a session finished a turn: `sessions/turns.py` sees it busy for at least 5 s, then idle for 6 s (a screen read can flicker; a pause to ask is covered by the attention alert, and sessions seen at startup are only learned). Not sent for the assistant, whose replies are the conversation itself.

A notification goes once its session is **settled**, meaning seen (not `unread`) and answered (not `needs_attention`). The app closes the ones it sees settled when its sessions change and when it comes to the front, using news newer than the notification (`useCloseSettledNotifications`). Outside the app, each visible push names the recent settled sessions previously notified on that subscription. It lists the newest first, within the encrypted Web Push size limit. A clear-only push (`kind: "clear"`) goes every 30 s to other browsers that still show settled ones. Apple's push service receives only visible pushes.

The worker clears a tag by replacement, not by lookup (`clearTags`, `lib/sw-notifications.ts`). It shows a silent notice under that tag, then closes what it just showed. Chromium on Android posts a notification with a tag as the shade's entry for that origin and tag (an installed app through its WebAPK: `NotificationManager.notify("p#<origin>#1<tag>", -1)`), so the notice replaces whatever the shade has under that tag. `getNotifications()` cannot be trusted to list it: Chromium drops a notification's row after 7 days or when the worker is registered again, though the shade keeps it. After a browser restart, `close()` on a listed one does nothing until it has been shown again. A push must leave one of the registration's notifications listed (Chrome counts its rows; with none it spends the site's budget and soon shows its own "updated in the background"). So a clear-only push that would leave nothing listed keeps one replacement on screen: "Notifications cleared — What you saw or answered on <daemon> was taken off this screen." The next push, or the app opened, closes it. A tag the device knows it closed and never showed again, and no longer lists, is not shown again just to close it. The worker keeps that on the device (`lib/shown-tags.ts`: tag, scope, time). The app, in front, clears the same way the settled sessions' tags it lists or showed and never closed (`useCloseSettledNotifications`); never a notice of the daemon's own (below), which goes only when the daemon names it. An unlisted tag the device showed after a clear was sent is left alone too. Each clear is in the `push-clear` diagnostics: what it was asked, what was listed, what it replaced, closed and held, by tag and time.

The daemon's own notices are kept as shown and named the same way, under the tag the app shows them by (after the daemon's ref; an older worker closes them by that tag too). `login` goes once the Claude login works again. `plan_usage:<provider>:<key>` (`plan_account` in the push) goes once that account is no longer limited (its reset time passed, or its usage read again shows the limit lifted); an older worker shows every account's under `plan_usage`, which the daemon keeps as shown too and names once no account is limited. `recovery` goes once no session waits to be started again. `inbox:<id>` goes once the item is done, deleted, its due date changed, or the item is changed since (any write of it). `trigger:<name>` goes once the trigger is gone or paused, or its news is 12 hours old: it is news, never a question (`notify/notices.py`). A clear can also be delayed or skipped, so the daemon keeps up to 64 attempted clears per subscription for later visible pushes, for up to a day from the original notification. The worker compares the daemon timestamps on the clear request and the notification to keep a newer notification when pushes arrive out of order. Older pushes and notifications without a daemon timestamp still use the session tag for cleanup.

Each session also has the owner's own level (`notify` on the session, `PUT /v1/sessions/{id}/notify`, kept in `session_marks` so every device agrees), set from its "⋯" menus: **all** (the default), **needs** — only when it needs the owner: attention as usual, and a finished turn only when its turn summary asks for them (`needs_action`, or status `need_input`; Remote Control writes the summary just after the turn, so the dispatcher waits up to a minute for it, and a session without one sends no "done"); such a turn also reaches devices that take no other finished turns — or **off**. It is meant for a session that checks on something every few minutes (`/loop`), whose every quiet round would otherwise be a "Done". A session another session starts (MCP `start_session`, the caller a session: on the hub, or a node's session through its hub, `<node>~<id>`) is given its level as it starts, from `notify.agent_started` (default **needs**, with auto-read: its finished turns are marked read as they end, so an agent's helper neither marks itself unread nor sends a "Done", while its prompts and errors still alert), or the level the starter asks for (`notify`: all, needs, off; below all, with auto-read). Its starter is kept in `session_marks.started_by`, once: a session started already keeps its marks when the setting changes, and its menu changes them like any session's. Sessions the owner starts (a device, the CLI, a trigger) start at all, as before.

The text (`notify/text.py`): the title is the session's name, like a message's sender; the body starts with what is wanted or what happened — "Approve Bash: npm run build", "Question: …", "Plan ready for review", "Error: …", "Done: <what it did>", or "Done, waiting for you: <what it left>" from Remote Control's turn summary — then where it runs ("nas · ~/projects/web"). Markdown is flattened to one line.

## App

- Vite + React + TypeScript PWA; Tailwind v4 tokens; shadcn/ui primitives; TanStack Router, TanStack Query, Zustand.
- Terminal view: the pane's screen plus scrollback, converted from ANSI to HTML lines and shown as selectable text in a natively (pixel-) scrolling box. Scrolling never touches tmux. Each snapshot is aligned with what is shown (lines pushed off the top, older lines added on top) and only changed lines are patched, keeping the reader's place. Nearing the top asks the stream for more history (300 → 1500 → 5000 lines). "Fit width to this screen" resizes the pane to the view, as wide as it and "Height" screens of it tall (1–4×, default 2×: a full-screen program keeps no scrollback, so a taller pane is what lets it show more than one screen; the view scrolls through it) (default for sessions muxtower started and for panes no terminal is attached to — `terminal_attached` on the session; a pane someone has open in a terminal keeps that terminal's size until asked; in a split window the window grows by the other panes' room and the pane is set exactly); turning it off, leaving, or closing the page calls `POST /v1/sessions/{id}/resize/release`, which unsets tmux's manual `window-size` and runs `resize-window -A`, so attached terminals get their size back.
- Daemons are first class: a persisted list `{id, name, url, token}`; one typed client per daemon; every query key starts with the daemon id.
- Sessions are classified five ways, everywhere the same: **status** (needs you, error, finished and unread, working, idle), **device** (the machine, as its daemon names it; a Remote Control session running on no daemon's machine is named by the kind of machine its folder is on — `/Users/…` is a Mac — or else "No environment": the Claude desktop app, for one, names no machine for its sessions and its log often no folder; the owner places such a session by hand (`PUT /v1/sessions/{id}/placement`: a device and a folder, where a folder inside one already listed on that device is offered that one, to file it with the rest, kept with their marks and over what the source says) or asks for its whole log to be read for the folder its tool calls ran in (`POST …/placement/detect`, on request only, since the daemon keeps just the end of each log; it only fills in the folder, for the owner to save), never guessed from tool output), **folder** (where the agent works, home shown as `~`: the folder Claude started in, or the deeper one its tools run in, read from the Remote Control log; for sessions on no daemon's machine only the log says) and **source** (muxtower, tmux, or how Claude Code was started: for a process on a daemon's machine, the `entrypoint` its process file states (`cli`, `sdk-cli`, an IDE…); for one elsewhere, the session's `remote-control-*` tag — `sdk` is the desktop app, which runs Claude Code through the SDK — since Remote Control's listing says CLI for every session). and **agent** (Claude Code, Codex…, from the session's runtime). Source and agent are apart on purpose: a "CLI" session can be either, and they ask, fail and are archived differently. The agent is said by a shape of its own, never a color, since color in the list is state; rows carry it only while the list holds more than one agent, and the session header always names it first.
- Screens: **Sessions** — one list of every session on every daemon, narrowed to a view (all, needs you, unread, working), a device or one of its folders, or a source, grouped by status (default), by device and then folder (sticky device headers over folder sections, a folder inside another listed one indented under it and named by the part below it, in the sidebar too), or by source, searchable; every group header (a device, a folder, a status) folds what is under it, remembered per grouping on this device, still counting what it holds and how many of those need you, and a search shows everything; rows leave out what their group already says, and slide to their new place when they change groups; a session opened from the list that then leaves it (opening an unread one reads it) stays at the bottom under "Just opened" until the list shows something else, so a mistaken tap is easy to see and undo; what needs you comes first with one-tap approval where there is a usual choice; the assistant is pinned on top. **Session** — header on one grid with the strips under it: while the layout hides the list, a ruled lead zone holding only what shows it as a drawer (on phones a back chevron, to switch without leaving the session; a swipe right past the first view opens it too, and a swipe left on it closes it), its count of sessions that need you on its corner; then one left edge for the name with its state, and under it role · project · machine as plain text (on phones the state first there, in its colour, and the machine left to the ⓘ); the view switch and a "⋯" menu (40 px touch targets on phones) for terminal settings, rename, auto-approve, archive (on phones read aloud too), the prompt waiting for an answer, the terminal or the conversation (a switch when both exist, and a swipe between them, by touch or a trackpad's sideways scroll: two pages that follow the finger and, let go, land in a short slide on the page its distance and speed point to, that page taking taps at once; at either end a swipe does nothing; both stay live while the session is open, the pane keeping its fit; replies are rendered Markdown — CJK-friendly emphasis — raw HTML shown as text; a run of tool calls is one line that opens to the calls: a single call's own description, else counts by kind such as "Ran 4 commands, read 2 files", failures counted apart), the input bar (one row: a "+" that opens the keys a phone lacks above it — esc, ^C, ^U (clears the agent's input line) and ⇧tab (cycles its mode) on the left, the arrows, and Enter at the right edge over Send: two rows with the arrows as an inverted T and a tall Enter on a phone, one row in a wider composer; the arrows repeat while held; on a computer, while the keys show and the box is empty, the keyboard's arrows, Enter, Esc and Shift+Tab drive them (not ^C or ^U, a browser's own keys), the key shown pressed — the message box, Send; pictures where the session takes them (`capabilities.images`): picked, pasted or dropped, shown as thumbnails at the top of the box, made at most 1568 px on the long side on the device, and sent with the message — into a terminal as the paths of files the daemon saves for a day and pastes in (Claude Code takes a pasted image path for the image), over Remote Control inside the message; a microphone where the daemon has speech to text, which turns the row into a recording bar (cancel, live waveform and time, done) and puts the words in the box to read before sending; what is typed is kept per session on this device until it is sent, through switching sessions or the phone closing the app; text selected in the terminal or the conversation can be quoted — a Reply button under the selection — and the quotes wait at the top of the message box, a line each with an accent bar, apart from what is typed, each removable, kept with the draft; a tap opens a card to the whole quote and a reply to that part alone (closed, the start of its reply shows under it); they go first in the message as Markdown quotes, each followed by its own reply, a terminal's box frame taken off and a long one cut to 12 lines; with a keyboard Enter sends and Shift+Enter is a new line, on a phone return is a new line and Send sends, and quoting leaves its keyboard down, so several can be quoted first; the Enter that picks an input method's word never sends). The New session dialog suggests the folders the daemon's sessions already use. Every row has the session's actions (mark read or unread, rename, hide or show, interrupt, archive; rename and archive where its capabilities allow). Archive is the one way to end a session: the agent ends and its history is kept (archive = end + keep); delete exists only for an archived session (it removes muxtower's copy; the agent's own transcript on disk is not touched). DELETE /v1/sessions/{id} on a live session that muxtower started archives it, so nothing ends without its history: swipe right on a touch screen (a swipe may start tilted and drift without turning into a scroll; a flick opens it), or the "⋯" that appears on hover with a mouse; the session page's menu has the same ones. Both "⋯" menus also set its notifications (all, only when it needs me, off; not in the swipe tray, which has no room), and a row whose level is not "all" shows its bell next to the name. Like an app: the browser's swipe navigation is off (`overscroll-behavior-x: none` on the root and every scroller), so a sideways swipe or a trackpad's two-finger swipe never goes back or forward in history; back and forward between pages and sessions go by the browser's buttons, its keys (Cmd+[ / Cmd+], Alt+←/→), a mouse's back and forward buttons (controls that keep the focus take the primary button only) and Android's system back. iOS Safari's edge swipe is the system's. **Daemons** — add by pairing link/QR or by hand, per-daemon push settings, and what this browser can do to put the app on the home screen: a one-tap Install where the browser offers it (Chrome installs a real app, whose notifications carry its name and icon), the way through Chrome's own menu while Chrome has not offered yet, the Share › Add to Home Screen steps on iPhone (needed there for push), and, in Android browsers that only add shortcuts, the way to Chrome (pair it with Add another device › Copy link); nothing when it already runs installed.
- Codex in tmux: a session muxtower starts reports through Codex's hooks (above), and for every Codex pane the `codex` runtime's screen rules (`runtimes/defaults/codex.toml`, after Codex's own TUI snapshots) give its state and approval menus — command, edit and network approvals, questions, the end of a plan (`plan_review`), a failed turn (`error`: a red "■" line while only the composer follows it) — and are the only source for one started elsewhere. Where the hooks fall short the runtime says so: Codex has no event for a failed turn, so `busy_stale_seconds` stops believing a "working" hook once the screen has shown its composer and nothing at work for that long (above); Plan mode's `request_user_input` tool is the hook-side question (its text reaches the phone, like Claude's `AskUserQuestion`); `enter_delay` puts a pause between typed text and its Enter, since Codex takes characters that arrive together for a paste and an Enter right behind them for a new line. `auto_approve_states` is as Claude's. Its pane is linked to its session through the rollout file its process holds open (`agents/codex/processes.py`: Codex keeps no per-process file), whose lines are its transcript (`agents/codex/rollout.py`, both the `user_message`/`agent_message` events of 0.146 and the `item_completed` ones since 0.164; code-mode scripts named by the tool they call), and its name comes from Codex's state database (read only). A plain `codex` is a client of Codex's shared app-server, which holds the rollout instead: then the thread is found in the state database from the pane's `codex` process (a thread id on its command line, else the interactive thread of its folder active since it started, told from its neighbours by the first message the pane shows and by not being held open by a Codex of its own). The process facts (open files, command line, folder, start time) come from /proc, or on macOS from the kernel (`infra/libproc.py`), `ps` and `lsof` only where neither answers. Approval prompts are never written to a rollout, so without hooks the screen is what says Codex waits.
- Codex headless (`[codex] headless`): muxtower runs a Codex app-server of its own on a private socket (`sources/codex/`; not Codex's default one, which the `codex` TUI would join) and starts threads in it from the New session dialog (`CreateSession.headless`, offered where `RuntimeInfo.headless`; `[codex] sandbox`, `approval_policy` and `model` say how they run). The app-server pushes each thread's status (active flags: waiting on an approval or an answer), its items as they start and complete and its requests (command, file and permission approvals, questions); muxtower answers them with the choices the request allows, never the ones that write a lasting rule. Threads it started are remembered and resumed when the app-server restarts.
- Codex shared (`[codex] shared`, `sources/codex/shared.py`): Codex keeps one app-server for the `codex` TUIs, the desktop app and editors of a machine, on a control socket in its home. muxtower joins it as one more client (never starting it) and subscribes to every thread it has loaded, found every few seconds: this is Remote Control for Codex. Each thread is a session (`source` `codex_shared`, `origin` from the client that started it: `codex_cli`, `codex_desktop`, `codex_vscode`) with its conversation, the approvals and questions it waits on — an answer from here resolves the dialog in the terminal or app too — messages (`turn/start`, or `turn/steer` while it works) and interrupt. A client hears only of what happens after it subscribed, so a request made before is flagged in the thread's status but cannot be answered from here ("waiting where it runs"; for a tmux pane the screen still can); such a flag nobody touched for ten minutes is a terminal that went away, and a thread idle for two hours is no longer listed (Codex keeps threads loaded long after their terminal has gone). A tmux pane whose Codex is one of these threads (`remote_id` is the thread id) is listed once, as the pane, with the thread's name and origin, as with Remote Control; text messages go through the app-server, keys and approvals through tmux. muxtower never archives a shared thread: that is Codex's history. Over the hub/node link a node's shared threads are its sessions like any other. Accounts: from `~/.codex/auth.json`, as for headless threads.
- Names: a tmux session running Claude Code goes by the name Claude Code gives it (its process file's `name`, what `/rename` set), not by its tmux session's, unless the owner named it in muxtower (on starting it or by renaming; kept as `named`); one also on Remote Control goes by its title there.
- History of full-screen agents: Claude Code with `tui: fullscreen` draws on the terminal's alternate screen, so tmux keeps no scrollback and the terminal view can only show the visible screen. Every tmux session whose Claude Code writes a transcript (`~/.claude/projects/<cwd as dashes>/<sessionId>.jsonl`, found through its process file) has a conversation read from that file (`sessions/transcripts.py`: its last 3 MB at first, then followed every 1.5 s and pushed on the stream), also when it runs Remote Control, since the transcript holds the whole history. Sessions report `alt_screen`; their terminal view shows a bar that switches to the conversation.
- Layout follows the width: phones show one pane at a time with bottom tabs; from `md` the list and the session sit side by side; from `lg` a sidebar adds the views, each device with its folders (foldable), and the sources, with their counts. The list's view, scope, grouping and search live in the URL; going back lands on the same list at the same scroll position.
- Terminal cells: non-ASCII characters get exactly the cells tmux counts (wide characters a centered two-cell box), so the grid holds whatever font a device falls back to. Fit measures one line of the real font and line height; when lines overflow and fit is off, the view offers "Fit width".
- No configuration is baked into the bundle. An optional `/config.json` (`{"daemons": [{name, url, token?}], "acknowledge_public_tokens"?}`) next to `index.html` supplies default daemons, written at build time from `MUXTOWER_APP_CONFIG`; a preset token requires the acknowledgement and shows a warning. The bundled copy served by the daemon advertises its own daemon.
