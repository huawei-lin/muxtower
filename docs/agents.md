# Agents, screen rules and permission modes

[README](../README.md) · [Install](install.md) · [Web app](web-app.md) · [More than one computer](multi-machine.md) · [Teams](teams.md) · [Agents](agents.md) · [Configuration](configuration.md) · [Security](security.md) · [Design](design.md)

## Agents

See [Adding a runtime](adding-a-runtime.md) for the adapter implementation guide.

| agent | state from | approve from the phone |
|---|---|---|
| Claude Code | hooks (exact tool and command) + screen rules | yes |
| Codex | hooks (exact tool and command, questions) + screen rules; also Codex's own app-server (see below) | yes |
| OpenCode | its own server's API, linked per pane (exact tool, questions, conversation) + screen rules as a fallback | yes |

For Claude Code, `muxtower run claude` passes `--settings` with HTTP hooks pointing at the daemon; nothing is written to your own `settings.json`. For Codex it passes the same hooks on the command line (`-c hooks=…`, trusted for that session only); nothing is written to `~/.codex`.

**OpenCode.** Install and configure `opencode` first (its provider and model, with `opencode auth login` or its own config), then start it from New session or `muxtower run opencode`. muxtower gives it its team tools: muxtower's MCP server is passed in `OPENCODE_CONFIG_CONTENT`, merged into the one you already set if you set one (your other keys and MCP servers stay; only the `muxtower` entry is muxtower's), with the session's token read from `MUXTOWER_MCP_TOKEN`, so the configuration holds no secret. If your own `OPENCODE_CONFIG_CONTENT` is not a JSON object, muxtower leaves it as it is and the session starts without the team tools (logged, without the value). A first prompt goes in with `--prompt`, so a team member started with `start_session` begins on its task. Each pane muxtower starts runs OpenCode with its API on 127.0.0.1 (`--port 0 --hostname 127.0.0.1`, OpenCode's own server, protected by a password made for that launch), and muxtower links to it: the session's state, its permission prompts and questions (Allow once, Allow always, Reject; answers to every question at once), its conversation as structured items, and Stop come from there, and a message is sent to it whole, held while it works. While the link is down (OpenCode restarting, or a pane muxtower did not start), screen rules give a coarser state and you work in its terminal. Archiving it ends it: if OpenCode ignores tmux's hangup, it gets SIGTERM and then SIGKILL, 5 seconds apart. Only OpenCode itself (the processes running as `opencode`, and a wrapper that started it in the pane), never what it started: a server it ran with `nohup … &` to outlive it keeps running; its conversation stays readable under Archived, read from OpenCode's own database without touching the provider tokens it also holds. A session that never linked (started before muxtower linked panes, or ended before its first message) is found there by its folder and when it ran: OpenCode stores the folder resolved, so a pane started in a symlinked folder is found under the folder it points to; when exactly one OpenCode conversation fits, it is that session's (read and resumed as if the link had said so), otherwise it shows none. Before its first message a pane has no conversation yet (OpenCode makes one only then): its conversation view says "No conversation yet" and fills in as soon as you send the first message. One gap: when you switch its TUI to another conversation (its sessions list, or a new one) without sending anything, OpenCode tells no one, so muxtower still shows, and sends a message to, the one it showed before, until you write in the new one there. A slash command (/compact, /new, /model…) is typed into its terminal, which runs it as on screen. Each OpenCode takes about 0.8–1 GB of memory while in use. Resume (an archived session, or one its machine interrupted) starts OpenCode again with `--session` and the conversation its link last showed, and links to it.

For more than one login, configure [CLI accounts per machine](design.md#multiple-cli-accounts-per-machine).
In New session, choose an Account independently of the Directory. Settings lists each
machine's configured accounts and their IDs.

**Codex without a terminal.** Codex keeps an app-server for the Codex clients on a machine (`codex` in a terminal, the desktop app, editors). With `codex.shared = true` muxtower joins it as one more client: every thread it has loaded is listed, with its conversation, its approvals and questions answered from the phone, and messages sent to it, as Remote Control does for Claude Code. A `codex` in tmux that runs there is listed once, as its tmux session. A request Codex made before muxtower looked is only flagged ("waiting where it runs"); muxtower never starts that app-server and never archives its threads. With `codex.headless = true` muxtower also runs an app-server of its own for threads started from the app's New session dialog (no tmux).

Screen rules are plain TOML. To read the shipped file of an agent, for example after an agent update or with a custom theme:

```sh
python -c "import muxtower, pathlib; print(pathlib.Path(muxtower.__file__).parent / 'runtimes/defaults/claude-code.toml')"
```

A file in `~/.config/muxtower/runtimes/` with a shipped agent's `name` changes that agent: write only what you change (see Runtime files below); a file with a new name adds an agent. Each rule maps a regex to a state (`needs_permission`, `needs_answer`, `needs_trust`, `plan_review`, `error`, `busy`, `idle`). The `[menu]` section sets the cursor glyph that marks the highlighted choice (`other_cursors` for a dialog that draws another one), `[approve.prefer]` sets which choice "approve" picks, and `[context]` reads what a dialog asks about off the screen (its tool and command, for approving it from elsewhere when no hook said). `[interaction]` says what a live dialog at the bottom looks like when no rule knows it: its footer's key hints (`hints`, each matched whole), the status bar's hints that are never a footer (`not_footer`), the lines that may sit under it (`chrome`) and how far up it may be (`bottom_lines`); a pattern there that does not compile is dropped alone, logged. The session page shows which rule matched. A pattern that takes too long on a screen (over 0.25 s) counts as no match and is left alone for a moment (1 s, up to a minute while it keeps happening); the log names it once.

### Runtime files

A file named for a shipped runtime **overlays** it: everything it leaves out is the shipped file's, so it keeps getting the shipped rules' fixes. Its own values are merged over the shipped ones and the result is checked like any runtime. Write only what you change:

```toml
# ~/.config/muxtower/runtimes/claude-code.toml
name = "claude-code"

[[rules]]                 # a shipped rule, by name: only the keys given change
name = "working"
pattern = 'esc\s+to\s+interrupt|Working…'

[[rules]]                 # a new rule: added
name = "my-dialog"
state = "needs_answer"
pattern = 'Pick a theme'

[[rules]]                 # a shipped rule dropped
name = "teach-auto-mode"
disabled = true

[menu]                    # a table merges key by key; this list adds one pattern to the shipped ones
not_choices = ['^\(press n for more\)']
```

How each field merges:

| kind | fields | merge |
|---|---|---|
| atomic | text, numbers, switches; a list whose order is meaning (an argv: `prompt_args`, `resume`, `name_args`; key steps: `interrupt`, `[deny] send`; patterns tried in order: `[context] detail`, `[menu] other_cursors`, a rule's `detail`; each state's list in `[approve.prefer]`) | yours wins whole |
| table | `[menu]`, `[context]`, `[interaction]`, `[approve]` (and `[approve.prefer]` per state), `[submit]`, `[stop]`, `[server]`, `[trust]`, `[usage]`, `[concierge]`, `mcp_env`, … | key by key, each by its kind |
| keyed list | `[[rules]]` by `name`, `[[permission_modes]]` by `id`, `[[usage.models]]` by `match` | an entry with a shipped key merges into it, a new one is added, `disabled = true` drops a shipped one |
| set | `auto_approve_states`, `auth_overrides`, `inherited_provider_env`, `cleared_sources`, `[menu] not_choices`, `[menu] checkboxes`, `[interaction] hints`, `not_footer` and `chrome`, `[submit] hook_events`, `[submit.ghost] colours` and `palette`, the `[trust]` lists | the shipped entries, then yours; removing one takes `replace` |

**Where a new rule goes.** Rules are tried in order, the first match wins. A new rule goes right after the last *guard rule*: a shipped dialog whose answer must never be a usual approval (a trust dialog, or one with its own `deny`, `hold_input` or `team_trust`: Claude Code's `mcp-server-trust`, `bypass-mode-confirm`, `workspace-trust`; Codex's `hooks-review`, `workspace-trust`). So it still comes before the catch-alls (`dialog-menu`, `working`), but never takes a trust dialog. In a file that also names shipped rules, a run of new rules sits next to the shipped rule that follows it in the file (else the one before it), never above a guard rule unless the file names that guard rule too. `before = "<rule>"` or `after = "<rule>"` puts a rule exactly there. A rule placed above a guard rule (a new one, or a shipped one the file moves above a guard it sat below), and a guard rule changed or disabled, is warned about in the log at each start, naming both rules.

**`replace`.** At the top of the file:
- `replace = ["rules", "menu.not_choices"]`: those fields (or keys of a table) are yours alone, not merged; one the file does not give is empty. With `replace = ["rules"]`, `disabled`, `before` and `after` mean nothing and are dropped, logged.
- `replace = true`: the whole file replaces the shipped runtime, as every file did before overlays (only what says what the agent and its CLI are, marked `Shipped` in `runtimes/spec.py`, is taken from the shipped file when the file leaves it out). Such a file no longer gets the shipped rules' fixes, and the log says so at each start.

**Bad entries.** A value that fails its checks is dropped, logged, and the shipped one kept: a rule (an override keeps the shipped rule, a new one is left out), a `[submit]`, `[stop]`, `[server]` or `[usage]` table (a bad `[submit.ghost]` goes alone: the box is still checked), a label or mark, a value of the wrong type. The runtime never goes down for it. `needs_trust` in `auto_approve_states` is always refused: a trust dialog is never auto-approved, whatever a file says (`replace = true` too). What confines the concierge (`[concierge]`'s `confine_args`, `reserved_args`, `allowed_tools`, `guard`) is always the shipped file's: a runtime file's values for them are ignored, logged, and `replace` cannot name them; a runtime file cannot make a shipped runtime that does not host the concierge host it, or change the hooks of one that does; its `model_args`, `instructions_args` and `reachable_args` may hold no reserved option; and the rest of what the concierge's command line and environment take from its runtime (`prompt_args`, `name_args`, `name_options`, `resume`, `option_values`, `mcp_env`, `mcp_env_merge`, `[server]`) is the shipped file's for it, started fresh or again: every other session gets yours. A runtime of your own (no shipped namesake) may host the concierge only with `allowed_tools` among `mcp__muxtower__*` (or its tools by name) and `ToolSearch`, else its `[concierge]` is dropped, logged; and it hosts it only when `concierge.runtime` names it: automatic picks a shipped runtime. Two files with one runtime's `name`: the last in file-name order is used (`claude-code.toml` after `claude-code.old.toml`), the other is refused, logged.

**At each start** the log says, per file, what it changed (`claude-code.toml overlays the shipped claude-code: rules changed working (shipped+user), added my-dialog (user, after workspace-trust), disabled teach-auto-mode; fields menu.not_choices (+1)`).

**A full copy from an earlier release** keeps working: it overlays too, and a copy that is current reads exactly as before. One that is out of date now gets what it lacks from the shipped file. The log then says, once per start, how it reads differently than before, by code, and that `replace = true` keeps the old result:

| code | the copy | before | now |
|---|---|---|---|
| D1 | lacks a field, table key or rule key | its default | the shipped value |
| D2 | lacks a shipped rule (or permission mode, usage model) | gone | back (`disabled = true` keeps it out) |
| D3 | lacks an entry of a set | gone | back (`replace = [path]` keeps it out) |
| D4 | has a rule under a name since renamed | one rule | both |
| D5 | has a bad rule overriding a shipped one | the rule dropped | the shipped rule |
| D6 | has a bad `[submit]`, `[stop]`, `[server]` or `[usage]` | off | the shipped table |
| D7 | has a bad label or mark | none | the shipped one |
| D8 | reorders the rules and lacks some | its order | its order, the missing ones next to their shipped neighbours |
| D9 | is one of several files with one name, not the last | dropped silently | refused, logged |
| D10 | has a value that fails the whole runtime (`enter_delay = "x"`) | the whole file ignored | only that value |
| D11 | has `needs_trust` in `auto_approve_states` | auto-approved | refused (`replace = true` too) |

No file is ever rewritten by muxtower.

**First prompt.** A runtime file says how its CLI takes a first prompt with `prompt_args`, `{prompt}` in one of them (`["--prompt={prompt}"]`, `["-p", "{prompt}"]`; the shipped Claude Code and Codex files: `["--", "{prompt}"]`). A file that says none still gets the prompt, as its last argument after `--`, but its CLI may not read it: the daemon logs a warning when it loads such a file, and `start_session` with a prompt says so in its answer.

**Marks.** muxtower ships generic shapes from [Lucide](https://lucide.dev) (ISC). Vendor logos are optional and belong to their owners. Follow their brand guidelines.

**Settings → Sessions → Session list → Use vendor logos** is on until you turn it off, but the hub downloads nothing by itself: until you select **Download missing logos** (or turn the switch off and on), agents keep their shapes. While none is downloaded, the app asks once atop the session list, for the first hub that has no logos, with **Download** (the same download) and **Dismiss**. Dismiss, or a download that brings a logo, is kept in that browser, so it does not ask there again; a failed download is not, and the prompt stays to try again. You can also run `muxtower marks fetch` on the hub and reload the app. No restart is needed. Existing logos and custom marks stay in place.

Only those actions contact jsDelivr. The hub checks each SVG against the SHA-256 digest pinned for its runtime from [Lobe Icons](https://github.com/lobehub/lobe-icons) ([static SVG package 1.107.0](https://www.npmjs.com/package/@lobehub/icons-static-svg/v/1.107.0), MIT). The app reads the hub’s local copies. For a node, the logo appears only when the runtime and shipped shape match. A custom node mark wins.

Files live in `~/.config/muxtower/marks/` with the switch and ownership hashes in `.vendor-marks.json`. Without that file (you never chose) the switch is on; a file that cannot be read counts as off. Switching off removes only unchanged downloads. If a download fails, the agent keeps its shape. Use **Download missing logos** to retry.

To use another one, for example an agent's own logo you may use, put it in `~/.config/muxtower/marks/`, named for the runtime (`<name>.svg`, the `name` of its runtime file: `claude-code`, `codex`, `opencode`). No runtime file is needed, and the runtime keeps everything else, its screen rules included:

```sh
mkdir -p ~/.config/muxtower/marks
cp my-mark.svg ~/.config/muxtower/marks/claude-code.svg
```

A mark there wins over the one a runtime file names. A file named for no runtime is ignored, and so is a symbolic link (it is never followed): both are named in the log. Hidden files (`.DS_Store`, an editor's `.claude-code.svg.swp`) are passed over without a word.

A runtime file can name its mark too, with `icon = "<file>.svg"`, an SVG file in the same folder as the TOML: for a new runtime of your own, or over a shipped one (a two-line file, `name` and `icon`, keeps everything else of the shipped runtime). Either way, the mark file must be a regular file (a symbolic link is not followed) and must:
- end in `.svg`, with no folder in its name;
- be at most 32 KB, UTF-8;
- have an `<svg>` root in the SVG namespace (`xmlns="http://www.w3.org/2000/svg"`);
- have no DOCTYPE;
- have nothing active: no `<script>` or `<foreignObject>`, no `on…` attribute, no link (`href`) but to a part of itself (`#…`).

For a mark you supply, only its shape counts. The app draws it as a mask in the text colour, so it follows the light and dark themes, and its own colours are ignored. A file that cannot be used is named in the log and gives no mark: one in the marks folder leaves the runtime the mark it had otherwise, one a runtime file names leaves a shipped runtime its shipped mark, and means none (a generic robot) for a new runtime or a `replace = true` file; the runtime itself still loads. Restart the daemon after changing a mark or runtime file by hand. A node's marks, its own marks folder's included, reach its hub when it connects, so its sessions show the node's marks.

Sessions that muxtower did not start (found in your own tmux) can be watched, answered and approved, but never killed.

## Permission modes

muxtower adds no permission flag of its own: a session asks you, or not, as its agent's own settings say (Claude Code's `defaultMode` in `~/.claude/settings.json`, Codex's `config.toml`). To start one otherwise, pick its **Permission mode** in the New session dialog (each runtime lists its own: plan, ask, accept edits, auto, bypass for Claude Code; untrusted, on request, full auto, full access for Codex), or set a default per runtime, with extra arguments, in the app's Settings (*New sessions*) or the config file:

```toml
[launch]
mode = { claude-code = "acceptEdits", codex = "on-request" }   # by runtime; "agent": its own settings decide
args = { claude-code = ["--model", "opus"] }
```

An entry for a runtime this machine lacks, or a mode that runtime does not have, is left out (the log says so); the rest applies. The keys from before (`claude_code_mode`, `claude_code_args`, `codex_mode`, `codex_args`) are still read, and kept in step when the app saves, so an older muxtower still finds them. One thing does not carry back: a setting put back to its default on an older muxtower returns after the upgrade, because the newer key keeps its stored value; reset it again there.

The mode is kept when a session is started again after a restart. A session starting another over MCP (`start_session`) inherits its own runtime, permission mode (including bypass/full access across runtimes), same-machine account, and auto-approve setting by default, and cannot escalate above the default or its own mode unless you turn `launch.agents_may_escalate` on.

A session a trigger starts uses its own mode per runtime (Settings › *Triggers*, or the config file), held to the same rule: one above the default starts in the default, and the firing's log says so.

```toml
[triggers]
start_mode = { claude-code = "auto", codex = "on-request" }
```

Until set, each runtime's own `trigger_start_mode` (in its TOML) applies: auto for Claude Code, on-request for Codex; a runtime without one starts in its default.

In an asking mode, team members stop at every permission prompt and tasks sent to them wait meanwhile: turn on auto-approve for such a session, or start it in auto or accept-edits mode.

## Antigravity CLI

Complete onboarding in `agy`, then run `muxtower run antigravity`. The CLI decides
permissions unless you select a mode. New session offers Plan first, Accept edits
and Auto. [Auto requires sandbox and account support](https://antigravity.google/docs/cli/reference/).
Recovery keeps Plan first and drops initial prompts and more permissive mode flags.

Use the app to pick an option on a complete numbered command, file edit, tool
or single-choice question. Check the terminal for sign-in, trust, plan review,
network access, wrapped or multi-select questions and ambiguous screens such
as a queued prompt still visible above a new menu. No option is auto-selected.

**Conversation and search.** For the default home, a unique open presence lock
or a validated hook can identify the conversation. muxtower reads
`transcript_full.jsonl` under `~/.gemini/antigravity-cli/brain/`, as the public
`transcript.jsonl` beside it clips long text (`<truncated N bytes>`); without the
full log it reads the public one. It skips thinking
and raw tool output. An ambiguous lock or a missing public log can leave only
Screen available. Archived conversations depend on the CLI keeping those logs.

**Optional integrations.** Run these on the agent machine as the daemon user,
with the same state directory. Install only the features you want.

| Command | What it adds |
| --- | --- |
| `muxtower local-hook agy-http install` | Authenticated lifecycle events and a conversation hint through a tagged entry in `~/.gemini/config/hooks.json` |
| `muxtower local-hook agy-mcp install` | Session tools through a local stdio bridge in `~/.gemini/config/mcp_config.json` |
| `muxtower local-hook agy-events install` | The original unauthenticated local file events, as an alternative to HTTP |

Replace `install` with `remove` to undo an installation. To switch from file
events to HTTP, remove `agy-events` first. Ordinary launches never edit these
files. The entries are global, but an unmanaged CLI gets no session tools.
After changes, start a new session. Rerun install to refresh a helper after
an upgrade. A changed entry or a different installation can prevent the
bridge from activating. Check the entry before trying again.

**Optional plan usage.** With a signed-in default profile and a CLI supporting
[`agy usage --json`](https://antigravity.google/docs/cli/reference/), add this
to the machine's `~/.config/muxtower/config.toml`, substituting the trusted
absolute path to its registered binary. Restart that daemon.

```toml
[plan_usage.cli]
antigravity = "/opt/example/bin/agy"
```

The path can only be set locally. While the hub enables plan usage, the daemon
runs the command at most every five minutes. The CLI may contact its service and
refresh its own credentials. muxtower never reads those credentials. A failed
command clears the reading. Each machine has one default profile slot, even
after switching logins in the same home. Alternate accounts are unsupported.
Remove the entry and restart to opt out.

### Headless setup

On headless Linux without a secrets service, agy may need SSH_CONNECTION to
find its file-stored login. Save this executable as `~/.local/bin/agy-headless`.

```sh
#!/bin/sh
SSH_CONNECTION='127.0.0.1 1 127.0.0.1 22' exec ~/.local/bin/agy "$@"
```

With that directory on the daemon's PATH, use this overlay in
`~/.config/muxtower/runtimes/antigravity.toml`. Otherwise use the absolute wrapper path.

```toml
name = "antigravity"
binary = "agy-headless"
```

## Side chat

In a supported session, open **Side chat** in the header or select text and choose **Side chat**. Each question runs that session’s CLI separately, on its own machine and login, and never types into its pane. It includes the question, any selected text and up to ten recent side exchanges (12,000 characters). Closing the panel leaves the request running for up to two minutes. The owning daemon keeps the last 20 exchanges separately. **New side chat** clears them before the next question. History kept by an earlier version stays with its session until then.

Side chat is offered on every running session, with an updated hub and node. A thread is forked only for a session muxtower launched whose conversation is known; any other session (one taken over from tmux, or not yet identified) is asked about with its recent prompts and replies, or with what its pane shows where there is no record. No particular CLI release is required; one that no longer knows a switch used to confine it fails the question instead of running without it. Environment-only credentials are unsupported.

Each question runs in the session’s folder, so it can read the project’s files and search the web. It changes nothing: it has no tool that writes, or a sandbox that refuses writes. Whatever it can read could reach a web search, if the text it was given asked for that.

| Agent | What each question runs | How it is confined |
|---|---|---|
| Codex | a temporary fork of the latest main thread (`codex exec … fork`) | read-only sandbox (no writes, no network from its shell), web search on; hooks, plugins and apps off |
| Claude Code | an unsaved fork of it (`claude -p --resume … --fork-session`) | safe mode, only Read, Glob, Grep, WebSearch and WebFetch, no MCP servers |
| Antigravity CLI | a print run given the recent prompts and replies, as it cannot fork | a private HOME holding only the login and your chosen model, with a hook that allows only `read_file` and `search_web`, and rules denying commands, writes and MCP |

OpenCode has no side chat. A fork can inherit subagent capabilities and, as it carries the whole thread, costs what that much context costs.

A failed fork is never retried automatically. **Retry** repeats the failed request. Choose **Ask with recent excerpt instead** to send recent visible prompts and replies (up to 12,000 characters) in place of the fork, alongside the selected text, question and recent side exchanges. Neither types into the terminal, and a fork never reads its screen.

Native Codex `/btw` shares the pane. Before sending, check in **Terminal** that the main composer has focus. Hooks and thread IDs can’t predict where input will go. Focus can change before delivery. Main chat messages, team messages, queued input and keys sent through the pane follow focus. Thread-addressed app-server RPCs bypass focus.

Once muxtower detects native `/btw`, answer prompts in **Terminal**. The app’s Approve and Deny actions, automatic approval and Enter retries (including **Send** on an earlier unsent message) stay disabled even after you close `/btw` or restart the daemon. This lasts until muxtower relaunches the CLI or, for an adopted terminal, until the pane process ends.
