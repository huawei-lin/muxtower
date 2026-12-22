# Configuration

[README](../README.md) · [Install](install.md) · [Web app](web-app.md) · [More than one computer](multi-machine.md) · [Teams](teams.md) · [Agents](agents.md) · [Configuration](configuration.md) · [Security](security.md) · [Design](design.md)

`~/.config/muxtower/config.toml`. Every key but LAN mode's (`lan`, `lan_networks`, `lan_name`: the file only, which a running daemon reads again when it changes) can also be set with an environment variable, and the common ones with `muxtower serve` flags.

| key | env | default | |
|---|---|---|---|
| `name` | `MUXTOWER_NAME` | hostname | how the daemon appears in the app |
| `host` / `port` | `MUXTOWER_HOST` / `MUXTOWER_PORT` | `127.0.0.1` / `8731` | listen address |
| `public_url` | `MUXTOWER_PUBLIC_URL` | — | the HTTPS address devices use |
| `lan` | file only | off | LAN mode (`muxtower expose lan`): `approved` (only `lan_networks`) or `private` (every private network this machine joins); read again while the daemon runs |
| `lan_networks` | file only | — | approved networks: `"<subnet> via <router> at <router's MAC>"`, without `at …` when the MAC address could not be read (any network with that subnet and router address matches), `"<subnet> via none"` (a network without a router, from `--no-router-network`), or `"<subnet> via any"` (this address range wherever it is met, whatever the router; also written when no router was seen) |
| `lan_name` | file only | this machine's `.local` name | the name LAN pairing uses |
| `extra_hosts` | — | — | fixed LAN listeners (private addresses, or `0.0.0.0`), bound at start |
| `push_contact` | `MUXTOWER_PUSH_CONTACT` | `public_url` | who push services may contact about this daemon's notifications (`mailto:` or `https://`); iPhones get no notifications without one or an HTTPS `public_url` |
| `cors.allowed_origins` | `MUXTOWER_CORS_ALLOWED_ORIGINS` | `["*"]` | restrict which app origins may call the API |
| `adopt_sockets` | `MUXTOWER_ADOPT_SOCKETS` | `["default"]` | other tmux servers to scan for agents |
| `audit.keep_days`, `audit.keep_rows` | `MUXTOWER_AUDIT_KEEP_DAYS`, `MUXTOWER_AUDIT_KEEP_ROWS` | `90`, `100000` | how long the audit log is kept, whichever is reached first (at least 8 days, 1000 rows; the rows limit never takes the last 8 days) |
| `audit.security_keep_days`, `audit.security_keep_rows` | `MUXTOWER_AUDIT_SECURITY_KEEP_DAYS`, `MUXTOWER_AUDIT_SECURITY_KEEP_ROWS` | `365`, `20000` | the same for its security events, what Settings › Security › History shows (at least 90 days, 1000 rows; the rows limit never takes the last 90 days); not on the settings page |
| `tmux_socket` | `MUXTOWER_TMUX_SOCKET` | `muxtower` | tmux server for sessions muxtower starts |
| `pairing.mode` | `MUXTOWER_PAIRING_MODE` | `device` | `shared`: every pairing hands out `pairing.shared_token` (for gates that must know each token) |
| `pairing.requests` | `MUXTOWER_PAIRING_REQUESTS` | `true` | pairing by request: a device that is not paired asks, a paired device allows it ([Security](security.md)); `false` leaves pairing codes only. A value that is not true or false turns it off, logged |
| `failed_tokens.enabled` | `MUXTOWER_FAILED_TOKENS_ENABLED` | `true` | limit wrong tokens per address ([Security](security.md)) |
| `failed_tokens.attempts` | — | `20` | different wrong tokens an address may present within the window (5 to 1000) |
| `failed_tokens.window_seconds` | — | `600` | the window (60 to 3600). A bad `failed_tokens` value is ignored, logged, and its default applies |
| `trusted_proxies` | `MUXTOWER_TRUSTED_PROXIES` | loopback | CIDRs of reverse proxies whose `X-Forwarded-For` is believed (for per-client rate limits, and the addresses a security incident shows) |
| `state_dir` | `MUXTOWER_STATE_DIR` | `~/.local/state/muxtower` | database, keys |
| `serve_ui` | `MUXTOWER_SERVE_UI` | `true` | serve the web app at `/` (and the glasses app at `/g2/`) |
| `cors.extra_headers` | — | `[]` | extra request headers apps may send, e.g. a gate's own credential header |
| `launch.<runtime>_mode` / `_args` | — | `"agent"` / `[]` | how new sessions start (permission mode, extra arguments): [Permission modes](agents.md#permission-modes) |
| `remote_control.enabled` | `MUXTOWER_REMOTE_CONTROL_ENABLED` | `false` | also list the Claude Code Remote Control sessions of the Claude account logged in here (private API; may break) |
| `remote_control.environments` | — | `{}` | `environment_id` → machine name to show (the API has no names) |
| `codex.shared` | — | `false` | also list, answer and message the threads of the Codex app-server this machine's Codex clients share |
| `codex.headless` | — | `false` | run Codex threads in an app-server of muxtower's own, started from the New session dialog |
| `codex.sandbox` / `.approval_policy` / `.model` | — | `workspace-write` / `on-request` / Codex's | how a headless thread runs (`danger-full-access` where Codex's sandbox cannot start, e.g. a container without user namespaces) |
| `summaries.provider` | `MUXTOWER_SUMMARIES_PROVIDER` | `off` | a runtime whose TOML declares a `summarizer`: `claude-code` (`claude -p`) or `codex` (`codex exec`), using that CLI's login on this machine, makes short versions of long replies; any other name is off (logged). Applies at once (with `summaries.model`); the app offers only those installed and signed in here (Settings › Voice › Read aloud: one switch) |
| `summaries.min_chars` / `summaries.eager` | — | `400` / `true` | replies longer than this get a summary; eager: as soon as a session needs you |
| `asr.provider` | `MUXTOWER_ASR_PROVIDER` | `off` | `groq` or `openai`: speech to text for voice replies (the glasses, and the app's microphone button) |
| `asr.api_key_file` / `asr.api_key` | `MUXTOWER_ASR_API_KEY` | — | the provider's key (keep it in a 0600 file) |
| `asr.language` / `asr.prompt` | — | detect / — | pin the language, e.g. `zh`; extra words or guidance for the recognizer (e.g. a line in the script to write a language in), after a short built-in English list of common terms (session names are never sent) |
| `tts.provider` | — | `off` | `azure`: Read aloud speaks in an Azure neural voice made on the hub (the official Speech REST API, mp3); `off`: the phone's own voice. It falls back to the phone's voice when there is no key, the cap or Azure's quota is reached, or Azure takes over 3 s |
| `tts.api_key_file` / `tts.api_key` | `MUXTOWER_TTS_API_KEY` | — | the Azure Speech resource's key (keep it in a 0600 file); the app shows only whether it is present |
| `tts.region` / `tts.voice` / `tts.style` | — | `eastus` / — / — | the resource's region; the voice (empty: one for the language spoken: Chinese `zh-CN-XiaoxiaoNeural`, English `en-US-AvaMultilingualNeural`, others likewise; a voice set always wins, and a multilingual voice says mixed text in one voice); an Azure speaking style (e.g. `chat`, `assistant`), empty for the voice's own |
| `tts.monthly_soft_cap` | — | `450000` | characters sent to Azure a month (counted on the hub, shown in Settings); then the phone's voice until the month turns. Azure's free tier (F0) is 500,000 neural characters a month |
| `listen.language` | — | `auto` | the language Read aloud and the glasses' summaries speak: `auto` (each reply's own) or a tag (`zh`, `en`, `ja`, …); Read aloud's own words ("a block of code", a limit reached) follow it |
| `listen.prompt` | — | a neutral English prompt | what the summarizer is told for a spoken summary; `{language}` stands for the language spoken. Empty: the default |
| `listen.rounds` / `listen.max_per_day` | — | `3` / `500` | Read aloud's spoken summaries: earlier prompts given as context; summaries a day, at most |
| Dictionary (Settings → Voice input) | — | empty | kept on the hub, for every device: **words** speech to text should know, which end its prompt (the first ones first, as many as fit in the last 224 tokens Whisper reads; the settings say when some do not), and **corrections** ("heard" → "write": case aside, whole words or phrases, anywhere in Chinese or Japanese, in order, each part replaced once) applied to every transcript. While Live is on, select a word on a session's screen and choose Add to dictionary. |
| `concierge.enabled` | `MUXTOWER_CONCIERGE_ENABLED` | on a fresh hub with an agent that can host it installed and signed in; else `false` | keep an assistant session running that you talk to instead of each session ([Teams](teams.md#the-concierge)). Applies at once. An install upgraded from a release before this default, where nothing set it, is set `false` once as it upgrades: an upgrade never starts one (the app offers it once). Where the config file sets it then, its value is stored too, so deleting that line later keeps it as it was. Never started on a node; a login lapsing, or joining a hub, never ends one: only setting it `false` does (it is archived) |
| `concierge.runtime` | — | `""` | the runtime it runs on (one whose TOML has a `[concierge]` table); empty: the first installed and signed in here |
| `concierge.model` / `.name` / `.cwd` | — | `""` / `Concierge` / `~` | its model (empty: its runtime's default, `sonnet` for Claude Code), display name and working directory |
| `concierge.remote_control` / `.args` | — | `true` / `[]` | also reachable from the agent's own apps (the Claude apps); extra arguments for its agent, dropped whole when one is an option muxtower sets to confine it (`--tools`, `--allowedTools`, `--mcp-config`, `--permission-mode`, `--chrome`, `--dangerously-*`, …) |
| `updates.check` | `MUXTOWER_UPDATES_CHECK` | `true` | on the hub: once a day, ask PyPI whether a newer muxtower is out, sending nothing about you, and say so quietly in the app's Settings › Machines (once the installed release is 7 days old, or at once for an important fix; [Updating](install.md#updating)). Nodes never ask: they follow `hub.update` |
| `notify.agent_started` | `MUXTOWER_NOTIFY_AGENT_STARTED` | `needs` | on the hub: the notifications of a session another session starts (MCP `start_session`), set once as it starts (its "⋯" menu changes it later; sessions started already keep theirs). `needs`: only when it needs you (an approval, a question, a plan, a trust prompt, a Claude Code dialog, an error), its finished turns marked read as they end, no "Done"; `all`: like any session; `off`: none, its turns marked read. The starter may ask for another (`start_session(notify=…)`). Sessions you start (the app, `muxtower run`, ⌘K, the API from a device, a trigger) are not touched |
| `hub.headers` | — | `{}` | as a node: headers sent with every request to the hub, for a gate in front of it |
| `hub.update` | — | `incompatible` | as a node: install the hub's version from PyPI and restart on it when the hub no longer speaks this one's protocol (`incompatible`), whenever the hub runs a later one (`always`), or never |

`MUXTOWER_NO_SETUP=1` (environment only): `muxtower` never offers `muxtower setup` by itself (it offers it only at a terminal, on a machine with nothing set up, anyway).

To run the daemon as a service, see [Install](install.md#run-it-as-a-service).
