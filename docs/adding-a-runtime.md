# Adding a runtime

Start with [Agents](agents.md) and [State detection](design.md#state-detection-runtime-adapters).
Paths below are relative to `daemon/src/muxtower/`. Add only capabilities you can verify
against the installed CLI and its documented interfaces.

## Build the adapter

1. **Declare the runtime.** Copy `runtimes/defaults/opencode.toml` to a new file in that
   directory. Keep a unique `name`, a display `label` and the executable's `binary`.
   Remove unsupported fields and plugin keys. Check defaults and overlay behavior in
   `runtimes/spec.py`. Set `default_state = "unknown"` when silence proves nothing.
   A bad entry in any field or plugin key the runtime adds disables that entry, logged;
   it never stops the daemon (AGENTS.md).
2. **Recognize screens.** Follow the ordered rules in `runtimes/defaults/codex.toml`.
   Capture a fresh prompt, work in progress, permission and trust dialogs, and a completed
   turn on an isolated tmux socket. Recreate their layout with fictional text in
   `daemon/tests/screens.py`. Match the input box with `prompt`, and test quoted dialogs in replies. Say what its lines look like in `[layout]`:
   the line its input box opens with and, when it has one, the edge it ends with (`closing`). A rule about the last
   thing said or done (working, failed) takes `last_item`, one about the bar under the box `status_bar`, never a number
   of lines: `scripts/check-screen-positions.py` refuses a new one. Add its screens to
   `daemon/tests/test_screen_layout.py`, which draws them at every width, height, draft and status bar. First match wins.
   Draw a row as the agent does: one it cuts at the pane's edge is cut in the tests (`cut`), not wrapped. Where little
   is left of a cut row, only a log's turn marks (`TranscriptKind.turn_mark`) or a hook say that it works; Codex has both,
   and a Codex pane with neither reads idle when its status row is cut before its timer
   shows a number and its unit.
   Name an error's kind in `[errors]`, by the code or the words the agent gives (`runtimes/errors.py`). An error must
   come from a hook, a log or a link too: a screen shows it only until a long draft or a small pane pushes it off. The
   screen is all there is for Antigravity, for OpenCode without its link, and for any pane without hooks: there an error
   off the screen is not seen, and the docs of a new runtime say so if it is one more. Read choices
   only through `Runtime.dialog_lines`. A trust dialog is always state `needs_trust`, and a
   shipped runtime never lists it in `auto_approve_states` (only an owner's own copy may). When structured state exists, screens are a fallback and cross-check.
3. **Start and control a turn.** Follow `runtimes/defaults/codex.toml` for
   `prompt_args` with a literal `{prompt}` slot, `resume` with the agent's conversation
   ID appended, and `interrupt` key steps. Verify prompts starting with a dash.
   Declare `[submit]` so a message is typed only into an empty box; if its empty box shows a placeholder or a suggested prompt, capture it with colours (`capture-pane -e`, and `#{cursor_x} #{cursor_y}`) next to typed text and declare how it is drawn in `[submit.ghost]` (as in `runtimes/defaults/claude-code.toml`), only the styles you saw: `faint`, or a grey by colour (`colours` for 16-colour codes, `palette` for 256-colour indexes, `rgb_grey` for truecolour), with `cursor_at_start`. A colour declared but never seen would let a draft in that colour, its cursor moved to its start, read as empty and go along with a message; an owner can add one in an overlay. Declare every shell escape in `shell_prefixes`. Allow only read-only or conversation-local
   commands in `agent_slash_commands`. Use `slash_via_terminal` for TUI commands as in OpenCode.
   Set `paste_is_one_prompt = true` only once you saw its prompt turn on bracketed paste (it writes `ESC[?2004h`
   at start: a throwaway tmux server started with `-v` logs what the pane writes): then only a text's start can be a
   slash command; without it, others' text is checked at every line.
4. **Connect team tools.** Copy the `mcp_env` pattern in `runtimes/defaults/opencode.toml`
   or, for a CLI configured by flags, the `-c mcp_servers…` args in `hooks/codex.py` (the
   token by environment variable name, never its value). Check that the CLI
   actually expands it. Let the launch wrapper supply the session token. Never put secrets
   in argv, logs or fixtures. Preserve existing settings. Never write to the agent's global
   config or the owner's repository. Omit injection if no safe session-scoped path exists.
5. **Read conversations.** Follow `claude-jsonl` or `opencode-db` in
   `sessions/transcript_formats.py`. Register a format and select it with `transcript`.
   Map a pane to an exact conversation ID using a launch ID, event or process plugin
   (`agents/plugins.py`). For recovery follow `sessions/finding.py` and reject ambiguous
   matches. The newest file in a shared folder can belong to another pane. Read stores
   read-only, off the event loop. Test stable sequence numbers, pagination, user and
   assistant text, tool calls, summarized results and errors. Verify archived access.
6. **Add structured events.** For hooks copy `hooks/codex.py` and register in
   `hooks/harnesses.py`. Keep standalone hook scripts stdlib-only like `hooks/relay.py`.
   For a linked server follow `sources/opencode/` and `sources/linked.py`. A documented
   Agent Client Protocol (ACP) connection needs its own adapter for the transport and
   events. Verify that it controls the same conversation before reporting its state.
   Never call private vendor APIs unless already vendored and documented in `docs/design.md`.
7. **Check login.** Follow `agents/account_readers.py` and the `login_check` entry in
   `runtimes/defaults/codex.toml`. Prefer a documented non-interactive status command.
   Never log in on the owner's behalf or read credential or token files beyond the
   documented login check.
8. **Report plan usage.** Follow `subscriptions/sources.py` and `subscriptions/reader.py`
   for the runtime's `plan` key. Keep account quotas separate from per-session token
   counts. Leave usage unavailable without a supported source.
9. **Choose a mark.** Add a generic Lucide shape of its own beside the TOML and name it in
   `icon`: each shipped runtime has a distinct one (`tests/test_runtime_icons.py`). See
   [Marks](agents.md).

## Preserve muxtower's guarantees

- Keep runtime and vendor names out of core logic. Select behavior by TOML capabilities
  and registered plugins (`scripts/check-runtime-names.py`, in `make check`, enforces it).
  Never match a device or brand to choose behavior.
- A send must deliver or report an error. Preserve the checks in `terminal/submit.py`,
  re-read live state before answering, and keep input queued while a blocking dialog is up.
- Only the owner may send shell escapes. Keep every non-owner path behind
  `sessions/shell_prefix.py`, including initial prompts and queued tasks.
- Keep the concierge confined by its shipped launch settings and guards
  (`concierge/launch.py`). A runtime override cannot grant those privileges.
- Never use pgrep, pkill or process-name patterns to stop anything. Stop only your
  recorded PIDs or the private tmux server you started. Never use the live hub.
- Keep screen patterns in TOML. Use `runtimes/patterns.py` and `matching.py` for
  configurable patterns. Avoid dynamic regular expressions and unbounded backtracking.
- Add thin tests for loading, classification and each capability using fake data only.
  Run focused tests first, then `make check` from the repository root. A new field that
  reaches `Capabilities` or any API model needs `make contract`, with the app and glasses
  change in the same commit.

### Global hook boundary

The PM approved an exception to the global configuration rule for Antigravity
because it has no per-launch hook path. A new runtime needs the same explicit PM
approval before adding a global hook. The opt-in command
`muxtower local-hook agy-events install` adds one tagged entry to
`~/.gemini/config/hooks.json`. The [CLI hook](https://antigravity.google/docs/hooks/)
does nothing outside managed panes. It records only event name, conversation ID,
transcript path and time under the session ID in the daemon's hooks directory.
It receives no muxtower token. The alternative `agy-http` hook and independent
`agy-mcp` bridge require separate explicit installation. Credentials reach each
enabled helper through the private launch environment. See
[Agents](agents.md#antigravity-cli) for activation and removal.
