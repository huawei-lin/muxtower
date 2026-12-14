# Agents, screen rules and permission modes

[README](../README.md) · [Install](install.md) · [Web app](web-app.md) · [More than one computer](multi-machine.md) · [Teams](teams.md) · [Agents](agents.md) · [Configuration](configuration.md) · [Security](security.md) · [Design](design.md)

## Agents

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

Screen rules are plain TOML. Copy the shipped file to change it, for example after an agent update or with a custom theme:

```sh
mkdir -p ~/.config/muxtower/runtimes
python -c "import muxtower, pathlib; print(pathlib.Path(muxtower.__file__).parent / 'runtimes/defaults/claude-code.toml')"
```

A file in `~/.config/muxtower/runtimes/` replaces the shipped one with the same name; a new file adds an agent. Each rule maps a regex to a state (`needs_permission`, `needs_answer`, `needs_trust`, `plan_review`, `error`, `busy`, `idle`). The `[menu]` section sets the cursor glyph that marks the highlighted choice (`other_cursors` for a dialog that draws another one), `[approve.prefer]` sets which choice "approve" picks, and `[context]` reads what a dialog asks about off the screen (its tool and command, for approving it from elsewhere when no hook said). The session page shows which rule matched. A pattern that takes too long on a screen (over 0.25 s) counts as no match and is left alone for a moment (1 s, up to a minute while it keeps happening); the log names it once.

**First prompt.** A runtime file says how its CLI takes a first prompt with `prompt_args`, `{prompt}` in one of them (`["--prompt={prompt}"]`, `["-p", "{prompt}"]`; the shipped Claude Code and Codex files: `["--", "{prompt}"]`). A file that says none still gets the prompt, as its last argument after `--`, but its CLI may not read it: the daemon logs a warning when it loads such a file, and `start_session` with a prompt says so in its answer.

**Marks.** Each agent is shown with a small single-colour mark in the session list, the filters and New session. The shipped runtimes use generic shapes (`asterisk.svg`, `hexagon.svg`, `braces.svg`, from [Lucide](https://lucide.dev), ISC), not any vendor's logo: muxtower ships no vendor's mark. To use another one, for example an agent's own logo you may use, put it in `~/.config/muxtower/marks/`, named for the runtime (`<name>.svg`, the `name` of its runtime file: `claude-code`, `codex`, `opencode`). No runtime file is needed, and the runtime keeps everything else, its screen rules included:

```sh
mkdir -p ~/.config/muxtower/marks
cp my-mark.svg ~/.config/muxtower/marks/claude-code.svg
```

A mark there wins over the one a runtime file names. A file named for no runtime is ignored, and so is a symbolic link (it is never followed): both are named in the log. Hidden files (`.DS_Store`, an editor's `.claude-code.svg.swp`) are passed over without a word.

A runtime file can name its mark too, with `icon = "<file>.svg"`, an SVG file in the same folder as the TOML: for a new runtime of your own, or a full copy of a shipped one. Remember that a file in `~/.config/muxtower/runtimes/` replaces the shipped runtime of that name, rules and all: only some fields (its label, its mark, how it is launched and read) are taken from the shipped file when yours leaves them out, never its screen rules, menu or approve settings. So start from a full copy of the shipped file and change it; a copy that leaves `icon` out keeps the shipped mark. At each start the log warns once about each such file: it names what the file leaves out and the shipped rules it lacks, and says that it no longer gets the shipped file's updates. Either way, the mark file must be a regular file (a symbolic link is not followed) and must:
- end in `.svg`, with no folder in its name;
- be at most 32 KB, UTF-8;
- have an `<svg>` root in the SVG namespace (`xmlns="http://www.w3.org/2000/svg"`);
- have no DOCTYPE;
- have nothing active: no `<script>` or `<foreignObject>`, no `on…` attribute, no link (`href`) but to a part of itself (`#…`).

Only its shape counts. The app draws it as a mask in the text colour, so it follows the light and dark themes, and its own colours are ignored. A file that cannot be used is named in the log and gives no mark: one in the marks folder leaves the runtime the mark it had otherwise, one a runtime file names means none (a generic robot); the runtime itself still loads. The marks folder and the runtime files are read when the daemon starts, so restart it after a change. A node's marks, its own marks folder's included, reach its hub when it connects, so its sessions show the node's marks.

Sessions that muxtower did not start (found in your own tmux) can be watched, answered and approved, but never killed.

## Permission modes

muxtower adds no permission flag of its own: a session asks you, or not, as its agent's own settings say (Claude Code's `defaultMode` in `~/.claude/settings.json`, Codex's `config.toml`). To start one otherwise, pick its **Permission mode** in the New session dialog (each runtime lists its own: plan, ask, accept edits, auto, bypass for Claude Code; untrusted, on request, full auto, full access for Codex), or set a default per runtime, with extra arguments, in the app's Settings (*New sessions*) or the config file:

```toml
[launch]
mode = { claude-code = "acceptEdits", codex = "on-request" }   # by runtime; "agent": its own settings decide
args = { claude-code = ["--model", "opus"] }
```

An entry for a runtime this machine lacks, or a mode that runtime does not have, is left out (the log says so); the rest applies. The keys from before (`claude_code_mode`, `claude_code_args`, `codex_mode`, `codex_args`) are still read, and kept in step when the app saves, so an older muxtower still finds them. One thing does not carry back: a setting put back to its default on an older muxtower returns after the upgrade, because the newer key keeps its stored value; reset it again there.

The mode is kept when a session is started again after a restart. An agent starting a session over MCP (`start_session`) can ask for a mode only up to that default, and never bypass or full access, unless you turn `launch.agents_may_escalate` on.

A session a trigger starts uses its own mode per runtime (Settings › *Triggers*, or the config file), held to the same rule: one above the default starts in the default, and the firing's log says so.

```toml
[triggers]
start_mode = { claude-code = "auto", codex = "on-request" }
```

Until set, each runtime's own `trigger_start_mode` (in its TOML) applies: auto for Claude Code, on-request for Codex; a runtime without one starts in its default.

In an asking mode, team members stop at every permission prompt and tasks sent to them wait meanwhile: turn on auto-approve for such a session, or start it in auto or accept-edits mode.
