# AGENTS.md — daemon

Python package `muxtower`: one command, `muxtower`: `muxtower serve` runs the daemon (FastAPI), the other subcommands manage it locally. It owns agent sessions in tmux on a dedicated socket (`-L muxtower`), detects what each agent is waiting for (the agent's hooks first — Claude Code, Codex — configurable screen rules as fallback), and exposes sessions, terminal I/O, approvals and Web Push over `/v1`. Optional session sources add sessions it reaches another way (Claude Code Remote Control). Talks to: tmux (subprocess, argv only), SQLite, Web Push endpoints, and when configured: Anthropic's Remote Control API, a speech-to-text provider (Groq/OpenAI), and the `claude`/`codex` CLI for reply summaries. Design: `../docs/design.md`.

## Setup / Test / Run

- Install: `poetry install`
- Run the daemon (dev): `poetry run muxtower serve --dev` (binds `127.0.0.1:8741`, never the real hub's 8731; state in `./.dev-state/`); the app's `npm run dev` proxies to it. Two worktrees at once: `--port <free port>` and `MUXTOWER_DEV_DAEMON=http://127.0.0.1:<port>` for the app
- Tests: `poetry run pytest`
- Lint/typecheck: `poetry run ruff check . && poetry run ruff format --check . && poetry run mypy src`
- Export the contract: `make contract` at the repo root

## Stack

- FastAPI · Python 3.11+ · raw `sqlite3` behind repository ports · Pydantic v2
- Background work: asyncio tasks started in the app lifespan (screen capture loop, push dispatcher, one poll loop per session source); blocking tmux and HTTP calls run in `asyncio.to_thread` with a timeout.

## Layering — domain folders + explicit ports

```
src/muxtower/
  sessions/   registry, create/rename/archive (archive = end + keep: the one way a session ends; DELETE on a live one archives it); directory.py: every session across sources, dispatch by capabilities;
              claude_processes.py: links a pane's Claude Code to its Remote Control session (one entry per agent)
              and to its transcript (claude_files.py: its process files and transcripts, read again only once they
              change); transcripts.py: a tmux session's conversation, read from that transcript;
              transcript_cwd.py: where its agent works now (`working_dir`), its transcript's latest folder, read
              once per version of the file (then only what was appended);
              queued.py: what waits in an agent's queue, sent in at once by the agent's own keys
              images.py / inline.py / media.py / media_reading.py / media_routes.py: the images and videos a
              conversation shows (paths it writes, images inside tool results), served by content, only those;
              marks.py: the owner's marks (unread, hidden, notify level); decorate.py: what the directory fills in; archive.py / archiving.py: archived sessions (ended, kept
              to read); finding.py: the conversation of a pane that never linked, found in its agent's store by its folder and time; placement.py: where the owner says a session runs; merged.py: a tmux pane and its Remote Control session as one entry;
              archived_bridges.py: an archived pane's Remote Control sessions end with it (never listed on their own); turns.py: finished turns;
              former_bridges.py: Remote Control sessions on their own that a live session's conversation ran before, found by
              their first message and folded into it (a node's sessions too: the hub asks each node, `carries`)
  agents/     agent plugins beyond the terminal: which session a pane runs, its transcript format
              (processes.py asks each in turn; codex/ here, Claude Code's in sessions/ for now; a plugin may
              use the pane's screen to tell agents of one folder apart);
              accounts.py: the account each agent here runs as
  sources/    other session sources, one folder each (remote_control: Anthropic's Remote Control API;
              codex: Codex threads run headless in muxtower's own Codex app-server, and, as shared.py,
              the threads of the app-server Codex's own clients share on this machine: Remote Control for Codex;
              opencode: the API a pane's own OpenCode serves, linked per pane by sessions/linking.py through
              the LINKED_PROTOCOLS registry of linked.py, and its database read-only once the pane has ended)
  nodes/      other daemons joined to this one (hub and nodes): as a hub, hub.py (who joined, their last
              report), source.py (their sessions as one more source), directory.py (what else goes to a
              node), processes.py (where the hub's Remote Control sessions run), link.py; as a node,
              client.py (join, reconnect), session.py (one open link), api.py (what the hub may do
              here), update.py (installing the hub's version from PyPI), store.py; protocol.py: the
              frames between them; routes.py
  lan/        LAN mode (`muxtower expose lan`): scan.py reads this machine's networks (no new dependency), router.py the router's MAC
              address or why it is unknown, identify.py asks for one again (commands only), commands.py runs what they read, plan.py
              (pure) says which private addresses to serve, live.py adds and removes listeners on the running
              uvicorn (`LanServer`), service.py is the loop (config file read again, fails closed, widening told),
              hosts.py the Host check on its listeners, name.py the .local name; its keys come from the file only.
              A router lookup here that can come back empty returns why (`Unknown`), never a silent None, and the CLI says it
              with one next step (`router.py` `next_step`)
  connection/ how a request reached the daemon, for display only (`GET /v1/connection`): registry.py (which headers mean
              what, a table), classify.py (pure), serve_config.py (what this machine's Tailscale serves, pure), words.py;
              service.py also turns Tailscale Funnel off. Nothing else may import it: a label is never an input to a
              decision (`tests/test_connection_spoofing.py`)
  continuing/ Continue in terminal: a Remote Control session only (the Claude app's) archived on the account, read
              back so, then resumed (`claude --resume`) in a pane on its machine, here or on a node (asked
              `claude_conversation` for its transcript, whether a process still holds it, and whether the start would pass
              there: checked before anything is archived); kept under Archived first (`keeping.py`: never gone, a failed
              start leaves it there with why and a Retry; `recover` after a stop; the run itself in the background,
              followed by GET); the Remote Control entry
              folds into the pane session, its marks, team, names and chips carried (`carry.py`); each run kept
              (`continued_sessions`), so a second click or a Retry never archives or starts twice
  shared/     files agents share with the owner (`share_file`, a session's own MCP tool): copied into the session's
              machine's store (`store.py`), shown as the call's own `shared` item (`items.py`), served with safe headers
              and byte ranges; a node's pulled by the hub in pieces (`nodes/shared.py`)
  subscriptions/ plan usage: the Claude and Codex plans this machine's CLIs are signed into (Default and each configured
              account, `sources.py`), read from their providers (never signing in again), told to the hub (`plan_usage` event), kept there per account (`GET /v1/plan-usage`);
              not `usage/`, which is what the daemon process uses
  tokens/     session token usage and context pressure, read from each agent's own logs by its runtime's `[usage]`
              (readers keyed by format, model windows and estimated API prices as data, the auto-compact window from
              the agent's settings); kept in SQLite; `Session.context`, `GET /v1/sessions/{id}/usage`, a node's over
              the link (`session_usage`); never plan usage
  summaries/  short versions of long replies: a Summarizer port (claude/codex CLI adapters), SQLite cache, background loop
  asr/        speech to text for voice replies: a Transcriber port (OpenAI-compatible adapter: Groq, OpenAI)
  concierge/  the owner's assistant: a session kept running on a runtime that can host it (launch.py: its confined command
              line; lifecycle.py: started, and started again in place of one before), watched sessions
  chips/      the app's groups of projects (`service.py`), order of projects (`project_order.py`) and their colours
              (`project_colours.py`: given as the hub first lists a project, under a lock), kept on the hub;
              a node asks its hub (HUB_METHODS)
  mcp/        MCP over HTTP at /v1/mcp (JSON-RPC, JSON responses): tools to list, read, message, approve sessions;
              `McpTools.listed`: the concierge alone also gets `concierge_tools` (the Inbox's, and `flag_tools.py`: read, pinned, hidden); no other list changes
  slash/      the slash commands the owner sends to sessions (`/compact`, `/model opus`), counted per runtime from
              `POST …/input` alone (a device's send, never an agent's or a team's), only the word and an argument
              of 100 characters kept, that argument offered only once the same full text was sent twice (until then
              an HMAC of it under the hub's key, never the text); suggested from the second use; kept on the hub (a node asks it, HUB_METHODS)
              `slash/syntax.py`: the one rule for what is a slash command (the text's start, after whitespace), used by the
              owner's memory, send_message's head, the guard on others' text (`sessions/shell_prefix.py`) and
              `claude_conversation.py`
  inbox/      the owner's Inbox, kept on the hub (a node asks it, HUB_METHODS): items with a version (a stale
              edit is a 409), handed as one team task, due dates acted on by the hub's own loop (schedule.py,
              firing.py: claimed in the same transaction, so exactly once), the weekly nudge to the concierge
  teams/      teams: each session's role (free text) and project (from git: origin remote, repository, folder)
              (remote_places.py: a session whose folder is on another machine, read there: a node is asked `place`)
              (describe.py: how a session is said: device, what reaches it, harness)
  terminal/   capture, input, resize, stream frames; submit.py: a typed message proved sent (a hook, its box), else
              Enter again, a few times, else "typed but not sent" (`Session.unsent`), and sent before the next message
              (given_up.py; typed_messages.py: those not proved yet);
              as_sent.py: a message without paste markers and control characters, before it is checked or noted;
              typed.py: whether the box holds that message (as text, or as the agent's token for a long paste), kept
              across a restart as a keyed digest (typed_repository.py), so it never passes for the owner's draft
  approval/   pending actions, approve/deny, auto-approve policy
  runtimes/   one adapter per agent (claude_code, codex, generic) + screen-rule engine + default rule TOMLs
  hooks/      agent hooks: one harness per agent (ports.py HookHarness; claude_code.py, codex.py, listed in
              harnesses.py), the shared event vocabulary and state (events.py), the stdlib-only relay
              for command hooks (relay.py), the ingest endpoint
  notify/     Web Push (VAPID, subscriptions, dispatcher)
  auth/       device tokens, pairing, request/WS auth dependencies; failed.py: wrong tokens limited per address;
              limits.py: the pairing limiters
  security/   security incidents: failed credentials counted (tracker.py, in bounded memory, from middleware.py, the
              outermost middleware), stored, audited and told (service.py; notices.py: one Todo item rewritten in
              place, a push at open and each step; a node tells its hub, `security` link event); the history API
              (routes.py: incidents, and the audit log's security actions, events.py); how long the audit log is
              kept, those actions longer (retention.py)
  infra/      tmux adapter (subprocess, argv only), SQLite (one shared connection) + migrations, event bus, audit log,
              watchdog.py (logs a blocked event loop with the stack it is stuck in)
  system/     health, /v1/me
  vendor/     third-party code copied in (with LICENSE + VENDORED.md); only adapters import it; not linted
  agent_text.py  one-line descriptions of tool inputs, shared by hooks and sources
  claude_conversation.py  Claude Code's event log → conversation items, shared by Remote Control and transcripts
  claude_taken_in.py      which Remote Control messages Claude Code has taken in: typed evidence, read from its events
  claude_next_step.py     Claude desktop's next-step box (its `wrap_up` tool call) → a `next_step` item with replies to pick
  errors.py   domain errors (NotFound/Invalid/Conflict/Forbidden) mapped to HTTP in app.py
  matching.py matching a pattern someone wrote, within a time limit and without holding the interpreter
  origins.py  CORS + WebSocket Origin policy
  config.py   settings (TOML + MUXTOWER_* env)
  app.py      FastAPI factory: routers, CORS, lifespan, static UI
  web.py      the bundled web app at /, and the glasses app at /g2/
  cli/        the `muxtower` entry point and its subcommands; setup/: `muxtower setup`, steps as data (steps.py), the
              background service (systemd user unit / launchd agent) behind an allow-listed System port (system.py)
```

Each domain folder keeps four roles in separate files: `routes.py` (parse, call service, shape response), `service.py` (logic; never imports FastAPI request/response or a concrete driver), `ports.py` (Protocols), and adapters (`repository.py` / `*_client.py`, the only code touching SQLite, tmux or the network). Services get their ports injected through FastAPI dependencies built in `app.py`; no module-level mutable state (no global `enabled` flags, no module-level caches), so tests can build an isolated app.

Split a file past 250 lines or once it mixes two domains.

Before muxtower drops an entry or skips keeping one, it reads the source's current state, never a cache or memory.

Whether a session shows in a list (listed, hidden, archived) is decided once, by `Session.listing`; code that lists or counts sessions for the owner (CLI, MCP) uses it. `archived_at` still answers "has it ended?". The CLI reads the API's responses into their models (`cli/recover.py` `sessions_of`), not raw dicts.

## FE/BE type contract

- Use `Session.cwd` for operations and `Session.folder` to show or group a session by folder.

- `/openapi.json` from FastAPI is the source of truth; `openapi.json` at the repo root is its committed export; the app generates types with `openapi-typescript` and calls through `openapi-fetch`.
- CI regenerates and fails on diff (`make contract-check`).
- Request/response bodies are Pydantic models, never raw dicts. No `dict[str, Any]` fields (they collapse to `Record<string, never>`); give them a model. Enums are `StrEnum` and must show up as string unions in the generated types — check the output when adding one.
- WebSocket frames are Pydantic models too, listed in the schema through a `GET /v1/stream/schema` route so they reach the generated types.

## Data access rules

- All SQL parameterized. Never interpolate anything into a query.
- Schema changes only through numbered migrations in `infra/migrations/`; the daemon applies them at startup.
- No per-user tables: one daemon = one owner. Device tokens are stored hashed (sha256), never in plaintext.

## Background work

- Nothing on the event loop blocks: no tmux, subprocess, file or SQLite call (the database's lock may be held by a
  slow thread), no node call, in an `async def` route, a WebSocket handler or a loop's own code; they go through
  `asyncio.to_thread`. A blocked loop stops every answer, stream and node link (their keepalive pings go
  unanswered); `infra/watchdog.py` logs one blocked past a second with what it was running.
- No thread of the daemon gets a lower OS priority (`nice`, the idle IO class): it shares the GIL and the locks
  with the event loop, and a thread the OS seldom runs while it holds one holds up the whole daemon while the
  machine is busy. A background job keeps to a share of the time by pausing instead (`search/indexer.py`).
- A WebSocket handler keeps reading its frames: whatever waits (the database, a peer's answer) runs beside the
  reading as a task, never before it or between reads. uvicorn stops reading a socket while a frame waits unread,
  so the peer's pings go unanswered and its link drops (`nodes/routes.py`: a node's welcome).
- What waits for something with a time limit of its own (a login, a probe, a pairing request) derives its timeout from
  that limit's setting, and a test asserts the two together: never a literal beside it, which goes wrong the day the
  setting changes.
- A loop's stop reason is distinguishable: crashed (logged with traceback by a done-callback), cancelled at shutdown, or finished.
- One capture loop serves every consumer (list, stream, push, auto-approve) through a shared in-memory cache owned by `terminal/`; consumers never call tmux on their own cadence. A session source works the same way: one poll loop fills its cache, everything else reads it. A cache shared by a loop thread and request threads is guarded by a lock that is never held across I/O.
- A source routes nothing itself: `sessions/directory.py` checks capabilities and dispatches; routes call the directory, never a source.
- Anything that sends keys or answers a prompt re-reads live state immediately before sending.
- A box look that can't recognise our own message says NO_BOX or UNKNOWN and keeps it as ours, never GONE: GONE needs
  an empty box, or one that showed the message before and no longer does (`terminal/typed.py`). A runtime with
  `[submit]` adds how it draws a paste to `RENDERINGS` (`tests/test_delivery_wedge.py`), as seen on the real agent.
- Text the daemon types into a session, or starts one with, that the owner did not write opens with muxtower's
  own head (`teams/heads.py`: a teammate's, an event's, a trigger's), so the conversation tells it from the
  owner's words; a head the text brings is taken off first (`strip_brought`). `scripts/check-daemon-writes.py`
  (in `make check`) finds each `SendInput(text=…)` and `prompt=` and fails unless
  `scripts/daemon-writes-allowed.txt` names its head function, or why it has none (the owner's route, a slash
  command, a node forwarding).
- Adapters translate their client's failures into domain errors (`Unavailable` → 502 for an upstream failure); vendor or httpx exceptions never reach a route.

## Auth & security

- No user accounts (see `../docs/design.md` → Auth). Every route except `GET /v1/health`, `POST /v1/pair/claim`, `POST /v1/pair/requests`, `POST /v1/pair/requests/status`, `POST /v1/nodes/claim` and the static UI requires a valid device token; hook routes require that session's hook token; `/v1/nodes/link` requires a node token, which opens nothing else.
- CORS: `cors.allowed_origins` defaults to `*` (safe: bearer tokens only, `allow_credentials=False`); allowed request headers are `Authorization`, `Content-Type` and the opt-in `cors.extra_headers` (a gate's credential header). WebSocket accepts same-origin or listed `Origin`s (any by default).
- Tokens accepted as `Authorization: Bearer`, WS subprotocol `bearer.<token>`, or `?access_token=` (never `?token=`, which gates count as a guess); the access log filter redacts it. Every 401 the daemon sends carries `X-Muxtower-Auth`, so clients can tell a revoked token from a gate in front.
- Pairing claim is rate-limited and single-use. Failed tokens are limited per address (`auth/failed.py`, `[failed_tokens]`):
  after 20 different wrong ones in 10 minutes whatever fails there gets the same 429, and a token a person wrote
  (`TokenService` `guessable`) is not compared; a generated token or a signed cookie always works. So a route checks a
  device token through `auth/deps.py` `verified` only, and reads what a request presents through `auth/presented.py`.
  Credentials are compared as bytes (text raises on a non-ASCII character). A burst is told as one incident
  (`security/`); banning is left to fail2ban or a gate in front. Code that answers 401/403 (or closes a
  socket 4401/4403) marks what it was (`security/middleware.py` `mark`, or `Unauthorized(…, mark)`): which credential
  was wrong, or why it is no guess; one left unmarked counts as `other` and is logged. A pairing request (`auth/requests.py`) is inert, kept in memory, and seen or decided only by a device (never the command's token: 409); its secrets travel in bodies only.
- Never launch anything but a registered runtime binary (or the configured summarizer CLI); no shell strings from the API. One more fixed command may run for a device's request: `tailscale serve --bg --https=<port> <proxy>` (`connection/tailscale.py`, `POST /v1/connection/funnel/off`), its port and proxy taken from Tailscale's own state, never the request; it only narrows what is exposed. A device's token only: no MCP tool, not in `CLI_WRITES`.
- Text muxtower types into a session for anyone but the owner (an agent's send_message, send_task or start_session, a
  trigger's, the Inbox's, a relay) is refused when a line of it would start with one of the session's runtime
  `shell_prefixes` (`!`): the agent would run it as a shell command, outside its tools (`sessions/shell_prefix.py`).
  The owner is a device caller (`Caller.is_owner`; a node's call only when the node says `owner`); their own input is
  never checked. A new writer checks it too. A session name holds no control character (`sessions/name_rules.py`).
- Text from agents is untrusted: a summarizer runs with no tools, settings or MCP servers, in an empty directory, and gets the text on stdin.
- MCP tools act with the calling device's token and every call is audited (`mcp:<tool>`). The concierge gets its own token, minted at each start and written only into its 0600 MCP config.
- Provider keys (speech to text) stay on the daemon; transcripts and recordings are never logged or stored.
- Every mutating action writes an audit row (who = token name, what, session). Rows are deleted after 90 days, security events (`SecurityAction`) after a year (`security/retention.py`): `AuditLog.ever` is reliable only for `paired`, whose newest row stays.

## Testing

- pytest + httpx `AsyncClient` against an app built by the factory with a temp state dir.
- A test that times one thing once against a second or less uses the `no_collection` fixture (`tests/conftest.py`): a full garbage collection stops the process for up to a second in the whole suite. Better still, the best of a few tries.
- tmux is replaced at the `TmuxPort` boundary by `tests/fakes.py`, Remote Control at `RemoteControlPort` by `tests/rc_fakes.py`, in unit tests; tests never call Anthropic. `tests/integration/` runs against a real tmux server on a throwaway socket (skipped when tmux is missing). Never touch the user's real tmux servers in tests.
- Anything read off the screen as a prompt or a menu goes through `Runtime.dialog_lines` (with or without the panel's frame), never the whole screen: the conversation above the input box quotes dialogs and echoes past prompts ("❯ " and its wrapped lines) that line up like choices.
- Screen rules are tested against screen samples in `tests/screens.py`, shaped like real captures (no side borders, full-width separators); a new rule or a rule fix adds a sample. Never commit a real capture: it contains someone's conversation.
- A bug fixed gets a regression test.
- A scheduled check (a look on a timer, as the update check's daily look) has one test from an empty store through
  the schedule, nothing seeded: a test that seeds the store cannot see a schedule that waits too long
  (`tests/test_hub_update.py`, the old look to the Update button).

## Forbidden

- String-interpolated SQL.
- Business logic in `routes.py`.
- A service importing libtmux, sqlite3, pywebpush or httpx directly instead of its port.
- Module-level mutable state shared across requests or tests.
- Raw dict request/response bodies.
- `except: pass` or a bare `except Exception` without logging.
- Secrets or tokens in logs, error messages, or git history.
- Hard-coded screen regexes in Python — screen rules live in the runtime TOMLs.
- A pattern someone wrote (a runtime's, a trigger condition's) matched with `re` — it goes through `matching.py` (`BoundedPattern`; for screens `ScreenPattern`, `runtimes/patterns.py`): under `re` one that backtracks exponentially holds the interpreter and stops the daemon. A pattern written here that reads outside text (a transcript, a payload) must be linear on it, or a `BoundedPattern` (`tests/test_matching.py` checks both).
- `hasattr`/`getattr` dispatch on a source or port, or a `# type: ignore` to call one: what a source may do is a Protocol it implements, checked with isinstance.
- Personal names, hosts or predecessor-project references anywhere (see root `AGENTS.md`).
