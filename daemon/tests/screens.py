"""Synthetic Claude Code screens shaped like the real dialogs the default rules target."""

import textwrap

PERMISSION = """\
● Bash(rm -rf build/)
────────────────────────────────────────────────
 Bash command

   rm -rf build/
   Remove the build directory

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, allow rm commands during this session
   3. No, and tell Claude what to do differently (esc)
"""

QUESTION = """\
Which database should I use?
❯ 1. SQLite
  2. Postgres
Enter to select · ↑/↓ to navigate · Esc to cancel
"""

PLAN = """\
Here is the plan.
How would you like to proceed?
❯ 1. Yes, and auto-accept edits
  2. Yes, and manually approve edits
  3. No, keep planning
"""

BUSY = """\
✻ Thinking… (12s · esc to interrupt)
"""

TRUST = """\
 Accessing workspace:
 /work/project
 Claude Code'll be able to read, edit, and execute files here.
 Security guide
 ❯ No, exit
   Yes, I trust this folder
 Enter to confirm · Esc to cancel
"""

# Claude Code's confirmation on its first start in bypass mode (without skipDangerousModePermissionPrompt),
# captured from Claude Code 2.1.318 at 120x40.
BYPASS_CONFIRM = """\
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  WARNING: Claude Code running in Bypass Permissions mode

  In Bypass Permissions mode, Claude Code will not ask for your approval before running potentially dangerous
  commands.
  This mode should only be used in a sandboxed container/VM that has restricted internet access and can easily be
  restored if damaged.

  By proceeding, you accept all responsibility for actions taken while running in Bypass Permissions mode.

  https://code.claude.com/docs/en/security

  ❯ No, exit
    Yes, I accept

  Enter to confirm · Esc to cancel
"""

AUTO_MODE_TIP = """\
❯ Use the Bash tool to run exactly this command: touch x.txt
● Done.
────────────────────────────────────────────────
  Teach auto mode about your environment?
  ❯ 1. Yes
    2. Not now
    3. Don't show again
  Enter to confirm · Esc to cancel
────────────────────────────────────────────────
❯
────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""

IDLE = """\
> 
  ? for shortcuts
"""

# Codex's TUI, as its own snapshot tests draw it.
CODEX_COMMAND = """\
  Would you like to run the following command?

  Reason: this is a test reason such as one that would be produced by the model

  $ echo hello world

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `echo hello world` (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""

CODEX_EDITS = """\
  Would you like to make the following edits?

  Reason: The model wants to apply changes

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""

CODEX_QUESTION = """\
  Question 1/1 (1 unanswered)
  Choose an option.

  › 1. Option 1  First choice.
    2. Option 2  Second choice.
    3. Option 3  Third choice.

  tab to add notes | enter to submit answer | esc to interrupt
"""

CODEX_WORKING = """\
• Working (12s • esc to interrupt)

› Ask Codex to do anything
"""

# A draft quoting numbered choices. The cursor is part of the text being edited.
CODEX_QUOTED_CHOICES = """\
  Would you like to run the following command?
  › 1. Yes, proceed
    2. No

  default
"""

# Captured from Codex 0.179.0 (paths and the first lines changed): its composer in its frame, the draft quoting a whole
# dialog, and one taller than its box, scrolled ("↑"), in a pane too short for the status bar.
CODEX_FRAMED_DRAFT = """\
• Done.

────────────────────────────────────────────────────────────
› Review this example
  Would you like to run the following command?

  $ echo hi

  › 1. Yes, proceed (y)
    2. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
────────────────────────────────────────────────────────────
  gpt-5.5 default · ~/projects/web
                                  ⚠ 2 warnings · f2 to view
"""

CODEX_FRAMED_SCROLLED_DRAFT = """\
────────────────────────────────────────────────────────────
› 14. item                                                 ↑
  15. item
  Would you like to run the following command?

  $ echo hi

  › 1. Yes, proceed (y)
    2. No, and tell Codex what to do differently (esc)
────────────────────────────────────────────────────────────
"""

# Its approval, captured the same way: no frame, and nothing at a line's start between the owner's message and it.
CODEX_COMMAND_UNDER_MESSAGE = """\
  >_ OpenAI Codex (v0.179.0)
     ~/projects/web

› please touch it


    ▸ Running touch /etc/probe



  Would you like to run the following command?

  Environment: local

  Reason: probe

  $ touch /etc/probe

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that
     start with `touch /etc/probe` (p)
  3. No, and tell Codex what to do differently
     (esc)

  Press enter to confirm or esc to cancel
"""

CODEX_IMAGE_DRAFT = """\
────────────────────────────────────────────────────────────
› [Image #1] 请检查图表

────────────────────────────────────────────────────────────
  gpt-5.5 default · ~/projects/web
  Reviewing the dashboard layout and checking the chart
  labels on mobile
  ⚠ Low usage remaining
"""

CODEX_IDLE = """\
› Ask Codex to do anything

  gpt-5.5 default · ~/projects/web
"""

CODEX_TRUST = """\
> You are in /home/me/projects/web
  Do you trust the contents of this directory? Working with untrusted contents comes with higher
  risk of prompt injection. Trusting the directory allows project-local config, hooks, and exec
  policies to load.
› 1. Yes, continue
  2. No, quit
  Press enter to continue
"""

CODEX_PLAN = """\
• Proposed Plan
  # Add a directory README

  ## Summary
  Create README.md with a brief overview of this directory and its text files.

  Worked for 1m 2s • 1:14 AM
  Implement this plan?
› 1. Yes, implement this plan          Switch to Default and start coding
  2. Yes, clear context and implement  Start a fresh thread (current context: 2% used)
  3. No, stay in Plan mode             Continue planning with the model
  enter select · esc back
"""

# A turn that failed, as Codex 0.165 draws it: the viewport is not full, so blank lines come between the
# red "■" line and the composer.
CODEX_ERROR = (
    "› say hi\n\n"
    "■ The 'no-such-model-xyz' model is not supported when using Codex with a ChatGPT account.\n"
    + "\n"
    * 18
    + "› Ask Codex to do anything\n\n"
    "  no-such-model-xyz default · ~/projects/web · Say hi\n"
    "  ? for shortcuts                                              ⚠ 2 warnings · f2 to view"
)

# The owner interrupted a turn: also a red "■" line, but not a failure.
CODEX_INTERRUPTED = """\
› Write an essay.
• An essay begins here
■ Conversation interrupted - use /feedback if something went wrong

› Ask Codex to do anything

  gpt-6.1-sol default · ~/projects/web
"""

# Dialogs known from the strings of Codex 0.165 (their titles and choices), drawn like the others.
CODEX_PERMISSIONS = """\
  Would you like to grant these permissions?

  Reason: needs to write outside the workspace

› 1. Yes, grant these permissions for this turn
  2. Yes, grant for this turn with strict auto review
  3. Yes, grant these permissions for this session
  4. No, continue without it

  Press enter to confirm or esc to cancel
"""

CODEX_APP_TOOL = """\
  Approve app tool call?

  Tool: search_issues

› 1. Run the tool and continue
  2. Run the tool and remember this choice for this session
  3. Cancel this tool call

  Press enter to confirm or esc to cancel
"""

CODEX_RATE_LIMIT = """\
  Approaching rate limits
  Switch to a model with lower credit usage?

› 1. Switch to the smaller model
  2. Keep current model
  3. Keep current model (never show again)
"""

# Claude Code at work in a narrow pane: the status bar's hint is cut short, the spinner line says it.
WORKING_NARROW = """\
⏺ Reading the rules.

✢ Misting… (22s · ↓ 1.9k tokens · thought for 7s)
  ⎿  Tip: Press Shift+Enter to send a multi-line message
──────────────────────────────────────────────────
❯ 
──────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle) · esc to inter…
"""

# A finished turn whose answer quotes the status bar's hint (and a spinner line) in its text.
DONE_QUOTING = """\
⏺ The rule matched "esc to interrupt" anywhere on the screen, like this line:
  ✢ Misting… (22s · ↓ 1.9k tokens)

✻ Worked for 1m 48s · done 3:30 PM · 1 shell still running
──────────────────────────────────────────────────
❯ 
──────────────────────────────────────────────────
  ⏵⏵ auto mode on · 1 shell · ↓ to manage


"""

MCP_TRUST = """\
────────────────────────────────────────────────
 New MCP server found in .mcp.json: docs

 MCP servers may execute code or access system resources. All tool calls require approval.

 ❯ 1. Use this and all future MCP servers in this project
   2. Use this MCP server
   3. Continue without using this MCP server

 Enter to confirm · Esc to cancel
"""

# A long conversation scrolled by on the screen (history), matching no rule: what every rule meets on
# most panes, most of the time. 20 000 characters.
LONG_IDLE = ("● Read 3 files and ran the tests; all 42 pass.\n  ⎿  src/payments/client.ts\n" * 280)[:20000] + IDLE

# At work, with a diff on screen that adds a dialog's words (a session editing these rules).
BUSY_QUOTING_DIALOG = """\
⏺ Update(tests/screens.py)
  ⎿  Added 12 lines
      225 + MCP_TRUST = \"\"\"\\\\
      226 +  New MCP server found in .mcp.json: docs
      227 +  Do you want to proceed?
      228 +  ❯ 1. Yes
      229 +  Enter to confirm · Esc to cancel

✻ Pondering… (41s · ↓ 2.1k tokens)
──────────────────────────────────────────────────
❯ 
──────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt
"""

# Idle, its reply quoting a dialog's words as the last thing it said.
IDLE_QUOTING_DIALOG = """\
⏺ The rule matched the footer of the trust dialog, which reads:

  ❯ 1. Yes, I trust this folder
    2. No, exit

  Enter to confirm · Esc to cancel
──────────────────────────────────────────────────
❯ 
──────────────────────────────────────────────────
  ? for shortcuts
"""

CODEX_IDLE_QUOTING = """\
• Codex asks "Would you like to run the following command?" before it runs one, and waits.

› Ask Codex to do anything

  gpt-5.5 default · ~/projects/web
"""

# An API error the agent ended its turn on (as Claude Code shows it: the error, then the turn's done line).
API_ERROR = """\
● Searched for 1 pattern, ran 2 shell commands

● API Error: Output blocked by content filtering policy

✻ Churned for 7m 4s · done 6:11 PM

────────────────────────────────────────
❯ 
────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""

# Idle after a turn that went on: the older errors scrolled up, one quoted in what the owner asked.
ERROR_SCROLLED_UP = """\
● API Error: Output blocked by content filtering policy

✻ Churned for 7m 4s · done 6:11 PM

❯ API Error: Output blocked by content filtering policy, what does that mean

● The API's output filter blocked that reply; it is not the project. Carrying on with made-up lyrics.

  Ran 4 shell commands

✻ Cooked for 2m 26s · done 9:30 PM

────────────────────────────────────────
❯ 
────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""


# First start (captured from Claude Code 2.1.318 and Codex with an empty config): it waits on the owner's
# choice before any session can begin, with no input box yet.
FIRST_THEME = """\
 Let's get started.

 Choose the text style that looks best with your terminal
 To change this later, run /theme

     Auto (match terminal)
 ❯ ✔ Dark mode
     Light mode
     Dark mode (colorblind-friendly)
     Light mode (colorblind-friendly)
     Dark mode (ANSI colors only)
     Light mode (ANSI colors only)

 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
  1  function greet() {
  2 -  console.log("Hello, World!");
  2 +  console.log("Hello, Claude!");
  3  }
 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
  Syntax theme: Monokai Extended (ctrl+t to disable)
"""

FIRST_LOGIN = """\
 Claude Code can be used with your Claude subscription or billed based on API usage through your
 Console account.

 Select login method:

 ❯ 1. Claude account with subscription · Individual, Team, or Enterprise
   2. Anthropic Console account · API usage billing
   3. 3rd-party platform · Amazon Bedrock, Microsoft Foundry, Google Vertex AI
"""

CODEX_FIRST_SIGN_IN = """\
  Welcome to Codex, OpenAI's command-line coding agent

  Choose how you want to use Codex.

> 1. Sign in with ChatGPT
     Usage included with Plus, Pro, Business, and Enterprise plans

  2. Sign in with Device Code
     Sign in from another device with a one-time code

  3. Use an OpenAI API key
     Pay for what you use

  4. Use Amazon Bedrock
     Connect using your AWS credentials

  Press enter to continue
"""

# A session editing these rules: the dialogs' words in a diff above its input box, and in its reply.
BUSY_QUOTING_FIRST_START = """\
⏺ Update(tests/screens.py)
  ⎿  Added 6 lines
      340 + Select login method:
      341 +
      342 + ❯ 1. Claude account with subscription · Individual, Team, or Enterprise
      343 +   2. Anthropic Console account · API usage billing
      344 + Choose the text style that looks best with your terminal
      345 + Syntax theme: Monokai Extended (ctrl+t to disable)

✻ Pondering… (41s · ↓ 2.1k tokens)
──────────────────────────────────────────────────
❯ 
──────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt
"""

IDLE_QUOTING_FIRST_START = """\
⏺ On a first start Claude Code asks:

  Select login method:

  ❯ 1. Claude account with subscription · Individual, Team, or Enterprise
    2. Anthropic Console account · API usage billing
    3. 3rd-party platform · Amazon Bedrock, Microsoft Foundry, Google Vertex AI
──────────────────────────────────────────────────
❯ 
──────────────────────────────────────────────────
  ? for shortcuts
"""

CODEX_IDLE_QUOTING_FIRST_START = """\
• A fresh Codex says "Choose how you want to use Codex." and lists:

  > 1. Sign in with ChatGPT
    2. Sign in with Device Code

  Press enter to continue

› Ask Codex to do anything

  gpt-5.5 default · ~/projects/web
"""

# AskUserQuestion with previews: the focused option's mockup in a frame beside the list (made-up content).
CLAUDE_QUESTION_PREVIEWS = """\
────────────────────────────────────────────────────────────────────────────────
 ☐ Highlight

How should the open session stand out in the list?

❯ 1. Accent bar + tint             ┌────────────────────────────────────────┐
     (Recommended)                 │ ▍● planner        now  ← accent bar    │
  2. Solid accent row              │   research · demo                      │
  3. Outline card                  │ ○ 天气 widget      19h                 │
  4. Type something.               │ ◌ lint fixes      2d                   │
                                   └────────────────────────────────────────┘

     Notes: press n to add notes

────────────────────────────────────────────────────────────────────────────────
 Enter to select · ↑/↓ to navigate · n to add notes · Esc to cancel
"""

# Claude Code 2.1.327 holding a message from another session (layout captured live, text made up).
PEER_MESSAGE = """\
❯ /rename lint fixer
  ⎿  Session renamed to: lint fixer

● Held peer message — from builder-7; preview: «Please rerun the lint step and tell me what fails.» — not
  delivered to Claude (1 held). The sender did not attest its permission mode and this session bypasses
  prompts. Review it below, or set "crossSessionInbound" to "accept".

──────────────────────────────────────────────────────────────────────────────────────────────────────────
 Held message from another session

 Another Claude session sent a message: from builder-7

 The sender did not attest its permission mode, and this session bypasses permission prompts.

 Message body (this is what will be delivered):
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 │ Please rerun the lint step
 │ and tell me what fails.
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 ❯ Deny — drop it and tell the sender it was declined
   Deliver this message to Claude
"""

# Claude Code 2.1.327 at its prompt after a turn, with its suggested next prompt drawn faint in the input line
# (layout and escapes captured live, text made up). The same screen without colours, as the monitor reads it.
RULE = "─" * 60
SUGGESTION_ANSI = (
    "● The tests pass. Want me to open a pull request?\n"
    "\x1b[38;5;246m✻\x1b[39m \x1b[38;5;246mBaked for 4s · done 9:12 AM\x1b[39m\n"
    f"\x1b[38;5;244m{RULE}\n"
    "\x1b[39m❯ \x1b[2myes, open it\x1b[0m\n"
    f"\x1b[38;5;244m{RULE}\n"
    "\x1b[39m  \x1b[38;5;211m⏵⏵ bypass permissions on\x1b[38;5;246m (shift+tab to cycle)\x1b[39m\n"
)
# An inverse cursor covers just the first grapheme of a faint suggestion.
INVERSE_SUGGESTION_ANSI = SUGGESTION_ANSI.replace("\x1b[2myes, open it", "\x1b[7my\x1b[0;2mes, open it")
TYPED_ANSI = SUGGESTION_ANSI.replace("\x1b[2myes, open it\x1b[0m", "yes, open it")  # typed by someone: plain

# Claude Code dialogs no rule knows by name: each one's chrome (top rule, title, option markers, footer) as
# Claude Code 2.1.331 draws it at 120 columns, its text made up. They are dialogs all the same.
TOP = "▔" * 100
DIALOG_TEACH_AUTO_MODE = f"""\
❯ Tidy the changelog for the docs site
● Done: the changelog lists the three fixes under 1.4.0.

{TOP}
  Teach auto mode about your environment?

  Claude Code reads this project, your recent Claude sessions, and optionally your shell history and other
  repositories. Claude analyzes this data and customizes auto mode to make better decisions.

    How you use Claude here     Mixed
  ❯ Also scan shell history     on
    Also scan your other repos  off
    Continue

  ↑/↓ to navigate · Space to toggle · Esc to cancel
"""

DIALOG_RESUME = """\
❯ Can the release notes go out with the next build?

● Yes: they are in docs/releases/1.4.md and the build picks them up.

✻ Worked for 1m 12s · done Thursday, Nov 5, 9:02 PM

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  Resume this conversation?

  This conversation has been inactive for 4d 2h 10m and is 412.7k tokens long. Resuming it will use about 9% of your
  5-hour usage limit.

  ❯ 1. Resume
    2. Start a new conversation  Claude can look this one up if you refer to it later

  Enter to confirm · Esc to resume
"""

PANEL_CONFIG_BOXED_SEARCH = f"""\
❯ Run the linter on the billing module
● Lint is clean.

{TOP}
  Settings  Status   Config   Usage   Stats

  ╭──────────────────────────────────────────────────────────────────────────────────────────────────────────────╮
  │ ⌕ Search settings…                                                                                           │
  ╰──────────────────────────────────────────────────────────────────────────────────────────────────────────────╯
  ❯ Auto-compact                                    on
    Show tips                                       on
    Reduce motion                                   off
    Thinking mode                                   on
    Verbose output                                  off
    Default permission mode                         Ask before acting
    ↓ 18 more

  ↓ to navigate · ↑ to switch tabs · Esc to go back
"""

DIALOG_MODEL = f"""\
{TOP}
  Select model
  Your pick is the default for new sessions. For other models, use --model.

    1.  Default (recommended)  Model A · Best for everyday tasks
  ❯ 2.  Model A ✔              For complex work and everyday tasks
    3.  Model B                Most efficient for simpler tasks
    ▸   More models

  ◐ Medium effort (default) ←/→ to adjust

  s to use this session only · Enter to save · Esc to cancel
"""

# The folder trust dialog of earlier versions, which no trust rule knows: a dialog.
DIALOG_TRUST_FILES = """\
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 Do you trust the files in this folder?

 /work/acme/web

 Claude Code may read files in this folder. Reading untrusted files may lead Claude Code to behave in unexpected
 ways.

 ❯ 1. Yes, proceed
   2. No, exit

 Enter to confirm · Esc to exit
"""

PANEL_PERMISSIONS = f"""\
{TOP}
  Permissions  Recently blocked   Allow   Ask   Deny   Auto mode   Workspace

  Claude Code won't ask before using allowed tools.
  ╭──────────────────────────────────────────────────────────────────────────────────────────────────────────────╮
  │ ⌕ Search…                                                                                                    │
  ╰──────────────────────────────────────────────────────────────────────────────────────────────────────────────╯
  ❯ Add a new rule…
    Bash(npm run test:*)
    Read(docs/**)

  ↓ to navigate · ←/→ to switch · / to search · Esc to close
"""

DIALOG_MCP = f"""\
{TOP}
  MCP servers
  3 servers

    Project MCPs (.mcp.json)
  ❯ ✔ docs                           4 tools
    ✔ tracker                        11 tools
    ⚠ calendar                       needs sign-in

  ↑/↓ to navigate · Enter to view · Esc to close
"""

DIALOG_RESUME_LIST = f"""\
{TOP}
  Resume session

  ╭──────────────────────────────────────────────────────────────────────────────────────────────────────────────╮
  │ ⌕ Search…                                                                                                    │
  ╰──────────────────────────────────────────────────────────────────────────────────────────────────────────────╯
  ❯ Plan the launch
    2 hours ago · main · 48 messages
    Fix the flaky upload test
    yesterday · fix-upload · 112 messages

  Ctrl+A to show all projects · Ctrl+B to only show current branch · Esc to close
"""

# The footer cut off (a short pane): its numbered choices still make it a dialog.
DIALOG_MENU_ONLY = """\
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  Resume this conversation?

  ❯ 1. Resume
    2. Start a new conversation
"""

# Choices to tick, with no footer on screen.
DIALOG_CHECKBOXES = """\
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  Pick the folders to index

  ❯ [x] src
    [ ] docs
    [ ] scripts
"""

# Not dialogs. The input box, empty, between its rules, as 2.1.331 draws it.
IDLE_BOX = """\
● The tests pass.

✻ Worked for 12s · done 9:12 AM
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
❯ 
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ bypass permissions on (shift+tab to cycle) · ← for agents
"""

# A reply that quotes dialogs' footers and choices, above the empty input box.
IDLE_QUOTING_FOOTERS = """\
● Claude Code's dialogs end with a hint line, for example:

    Settings  Status   Config
  ❯ 1. Resume
    2. Start a new conversation
  [ ] docs
  [x] src

  Enter to confirm · Esc to resume
  ↑/↓ to navigate · Space to toggle · Esc to cancel
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
❯ 
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""

# At work, the hint "esc to interrupt" in the status bar.
BUSY_BOX = """\
● Reading the upload handler.

✢ Misting… (22s · ↓ 1.9k tokens)
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
❯ 
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt
"""

# The status bar alone at the bottom (the box scrolled off, a pane a few rows tall): no dialog either.
STATUS_BAR_ONLY = """\
● Reading the upload handler.
  ⏵⏵ auto mode on · 1 shell · ↓ to manage · esc to interrupt
"""

# Claude Code 2.1.335 at work with a message queued (layout as captured live, text made up): a tool running, its
# spinner line under the hint; or writing a reply, the hint right above the box.
_BOX = "Press up to edit queued messages"
QUEUED_TOOL = f"""\
● Running the test suite · 9s
  ⎿  $ make test
     (ctrl+b to run in background)

❯ Then open the pull request
  ⎿  Queued · ctrl+x ctrl+s to send now




✢ Misting… (11s · ↓ 164 tokens)

{RULE}
❯ {_BOX}
{RULE}
  ⏸ manual mode on · esc to interrupt
"""
QUEUED_REPLY = f"""\
● The upload handler reads the file in pieces, and each

❯ Then open the pull request
❯ And tag it
  ⎿  Queued · ctrl+x ctrl+s to send now
{RULE}
❯ {_BOX}
{RULE}
  ⏸ manual mode on · esc to interrupt
"""
QUEUED_NARROW = QUEUED_REPLY.replace("⎿  Queued · ", "").replace(RULE, "─" * 34).replace("interrupt", "int…")
# A notice at the right edge, right above the box.
QUEUED_NOTICE = QUEUED_REPLY.replace(f"send now\n{RULE}", f"send now\n{' ' * 30}You've used 80% of a limit\n{RULE}")
QUEUED_DRAFT = QUEUED_TOOL.replace(_BOX, "wait, not th")  # half a message typed in the terminal
QUEUE_TAKEN = QUEUED_TOOL.replace("  ⎿  Queued · ctrl+x ctrl+s to send now\n", "").replace(_BOX, "")
QUEUE_QUOTED = QUEUE_TAKEN.replace("● Running", "  ⎿  Queued · ctrl+x ctrl+s to send now\n● Running")


# Claude Code 2.1.336 captures with example URLs. The first-start code screen keeps a wrapped URL.
LOGIN_SELECT = """\
 ▐▛███▛█   Claude Code v2.1.336
▝▜██████▀  Opus 5.5 · API Usage Billing
 ▝▝   ▝▝   /tmp

▎ Auto mode is now Claude Code's default permission mode.
▎ Auto mode lets Claude handle permission prompts automatically. Claude checks each tool call for
▎ risky actions and prompt injection before executing, runs the ones it assesses as lower-risk, and
▎ blocks the rest.
▎ https://example.com/docs/permission-modes

❯ /login

────────────────────────────────────────────────────────────────────────────────────────────────────
  Login

  Claude Code can be used with your Claude subscription or billed based on API usage through your
  Console account.

  Select login method:

  ❯ 1. Claude account with subscription · Individual, Team, or Enterprise
    2. Anthropic Console account · API usage billing
    3. 3rd-party platform · Bedrock, Microsoft Foundry, Google Vertex AI

  Esc to cancel
"""


LOGIN_CODE = """\
 ▐▛███▛█   Claude Code v2.1.336
▝▜██████▀  Opus 5.5 · API Usage Billing
 ▝▝   ▝▝   /tmp

▎ Auto mode is now Claude Code's default permission mode.
▎ Auto mode lets Claude handle permission prompts automatically. Claude checks each tool call for
▎ risky actions and prompt injection before executing, runs the ones it assesses as lower-risk, and
▎ blocks the rest.
▎ https://example.com/docs/permission-modes

❯ /login

────────────────────────────────────────────────────────────────────────────────────────────────────
  Login

  Browser didn't open? Use the URL below to sign in (c to copy)

https://example.com/oauth/authorize?client_id=example

  Paste code here if prompted
  ╭──────────────────────────────────────────────────────────────────────────────────────────────╮
  │                                                                                              │
  ╰──────────────────────────────────────────────────────────────────────────────────────────────╯

  Esc to cancel
"""


ONBOARD_CODE = """\
.......█ █   █ █..........................................

 Browser didn't open? Use the URL below to sign in (c to copy)

https://example.com/oauth/authorize?
client_id=example

 Paste code here if prompted

 ╭─────────────────────────────────────────────────────────────────────────────────────────────────╮
 │                                                                                                 │
 ╰─────────────────────────────────────────────────────────────────────────────────────────────────╯

 Esc to go back
"""


# A turn at work whose spinner says little for a long while (layouts as Claude Code 2.1.336 draws them, text made
# up): the spinner line and the status bar's "esc to interrupt" stay through all of them.
BASH_SILENT = f"""\
● Bash(make e2e)
  ⎿  Running…

✶ Ruminating… (14m 12s · ↓ 1.2k tokens)

{RULE}
❯ 
{RULE}
  ⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt
"""
SUBAGENT = f"""\
● Task(Find the flaky test)
  ⎿  Bash(git log --oneline -50)
     +12 more tool uses (ctrl+o to expand)

✢ Herding… (6m 3s · ↑ 8.1k tokens)
{RULE}
❯ 
{RULE}
  ⏵⏵ auto mode on (shift+tab to cycle) · ← for agents · esc to interrupt
"""
COMPACTING = f"""\
● The upload handler now streams.

✻ Compacting conversation… (1m 40s · ↓ 3.4k tokens)
{RULE}
❯ 
{RULE}
  ⏸ manual mode on · esc to interrupt
"""
API_RETRY = f"""\
● Reading the upload handler.

✳ Pondering… (4m 51s · ↓ 12 tokens)
  ⎿  API Error (529 Overloaded) · Retrying in 38 seconds… (attempt 7/10)
{RULE}
❯ 
{RULE}
  ⏸ manual mode on · esc to interrupt
"""
# Writing a reply: no spinner line, only the status bar's hint says it works.
REPLYING = f"""\
● The upload handler reads the file in pieces, and each

{RULE}
❯ 
{RULE}
  ⏸ manual mode on · esc to interrupt
"""
# Its own transcript view (ctrl+o) at work: neither the box nor any sign of work.
TRANSCRIPT_VIEW = """\
● Bash(make e2e)
  ⎿  Running…

  Showing detailed transcript · ctrl+o to toggle
"""
# A turn the owner stopped (Esc): Claude Code sends no Stop hook after it.
INTERRUPTED = f"""\
❯ Fix the upload handler
  ⎿  Interrupted · What should Claude do instead?

{RULE}
❯ 
{RULE}
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
# /login opened during a turn that failed to sign in, then Esc: back at the box, and no Stop either.
LOGIN_ESCAPED = f"""\
❯ What does this screenshot show?
  ⎿  [Image #1]
  ⎿  Please run /login · API Error: 401

❯ /login
  ⎿  Login interrupted

{RULE}
❯ 
{RULE}
  ⏵⏵ auto mode on (shift+tab to cycle)
"""


# Claude Code's own tabbed panels (2.1.346, 120x40, captured with `tmux capture-pane -p`, then scrubbed): /config,
# /status, /usage. The owner opened them; the agent asks nothing. Each has its own footer (/usage scrolls and shows
# none); all have the tab row under the top rule. Which tab is selected shows only in colour.
PANEL_CONFIG = """\
⚠ 1 MCP server needs authentication · run /mcp
▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
  Settings  Status   Config   Usage   Stats

  ⌕ Search settings…

  ❯ Auto-compact                                on
    Auto-compact window                         auto (400k tokens) ›
    Idle compaction                             on
    Continue automatically at usage limit       on
    Switch models when a message is flagged     Switch automatically ›
    Show tips                                   on
    Reduce motion                               off
    Show Clawd carrying files                   off
    Thinking mode                               on
    Thinking can't be turned off for Opus 5.5
    Fast mode (Opus 5.5)                        off
    Prompt suggestions                          on
    Session recap                               on
    Rewind code (checkpoints)                   on
    Dynamic workflows                           on
    Ultracode keyword trigger                   on
    Dynamic workflow size                       medium (default)
    Artifacts                                   on
    Verbose output                              off
    Terminal progress bar                       on
    Show turn duration                          on
    Precompute compaction                       on
    Time format                                 auto ›
    Default permission mode                     Bypass Permissions
    Worktree base ref                           fresh
    Use auto mode during plan                   on
    Respect .gitignore in file picker           on
    Skip the /copy picker                       off
    Copy on select                              on
    Auto-scroll                                 on
    ↓ 20 more

  ↓ to navigate · ↑ to switch tabs · esc to go back
"""
PANEL_STATUS = """\
 ▝▝   ▝▝   /…/projects/demo · /rc

▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
  Settings  Status   Config   Usage   Stats

  Version:           2.1.346
  Session name:      /rename to add a name
  Session ID:        00000000-0000-4000-8000-000000000000
  Session kind:      interactive
  Peer address:      uds:/tmp/cc-socks/12345.sock
  cwd:               /home/user/projects/demo

  Login method:      Claude Max account
  Organization:      user@example.com's Organization
  Email:             user@example.com
  Cloud sessions:    GitHub connected

  Model:             opus (claude-opus-5-5)
  MCP servers:       11 connected, 6 need auth · /mcp
  Setting sources:   User settings
  Auto mode server:  Disabled

  ←/→ to switch · esc to close
"""
PANEL_USAGE = """\
 ▝▝   ▝▝   /…/projects/demo · /rc

▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
  Settings  Status   Config   Usage   Stats

  Current session
  █████▌       ┃                                     11% used
  Resets 2:40pm (UTC) · 1h 19m of 5h

  Current week (all models)
  ██┃                                                4% used
  Resets Dec 19, 1am (UTC) · day 1 of 7

  Current week (Fable)
    ┃                                                0% used
  Resets Dec 19, 1am (UTC)

  What's contributing to your usage?
  Approximate · sessions on this computer only

  Last 24h · shares overlap

  99%  Check which models your subagents use · share covers whole sessions, not
       only subagents
  89%  Start fresh when you switch tasks · run /clear
  31%  Compact before you step away · run /compact
  18%  See what fills your context · run /context
  14%  Ask Read for less · up to 21k tokens, 30 times

  Subagents               % of usage
  Explore                         9%

  MCP servers             % of usage
  muxtower                       11%

  Usage credits
  You're out of usage credits · /usage-credits to buy more

  Fast mode draws from usage credits, even if your plan has usage left.
                                                                                                                       ↓
"""

# OpenCode's TUI (1.18, 34 rows), hand-written after real screens' layout, never a capture: the fallback
# rules' samples.
# Its start screen: the logo, its input box mid-screen, a tip, the folder.
OPENCODE_START = """\










                                                       ▄
                          █▀▀█ █▀▀█ █▀▀█ █▀▀▄ █▀▀▀ █▀▀█
                          █  █ █  █ █▀▀▀ █  █ █    █  █
                          ▀▀▀▀ █▀▀▀ ▀▀▀▀ ▀▀▀▀ ▀▀▀▀ ▀▀▀▀


                  ┃
                  ┃  Ask anything… "How is the launch planned?"
                  ┃
                  ┃  Build · some-model         Some Provider
                  ╹▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀
                                                            tab agents  ctrl+p commands



                         ● Tip Press f2 to switch between recent models






  ~/projects/launch:main                                                           1.18.30

"""

# Idle after a turn: an empty box at the bottom (no placeholder), the status line.
OPENCODE_IDLE = """\

  ┃
  ┃  Say hello in one word.
  ┃

     Hello

     ▣  Build · some-model         · 1.9s



















  ┃
  ┃
  ┃
  ┃  Build · some-model         Some Provider
  ╹▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀
   ~/projects/launch                                         12.0K (1%) · $0.02  ctrl+p commands

"""

# At work: "esc interrupt" and "ctrl+p commands" both in the status line.
OPENCODE_WORKING = """\
  ┃

     Hello

     ▣  Build · some-model         · 1.9s

  ┃
  ┃  Plan the launch in five steps.
  ┃

     Thought · 4ms

     Launch plan

     1. Freeze the release branch and tag a candidate build.
     2. Run the full check and the smoke tests on the candidate.
     3. Write the release notes from the merged changes, grouped by
     the part of the product they touch, with the fixes first.

     4. Publish the build to the stable channel during the morning
     window, when the team is around to watch the error rates.

     5. Announce it, then watch the support queue and the dashboards
     for a da

     ▣  Build · some-model

  ┃
  ┃
  ┃
  ┃  Build · some-model         Some Provider
  ╹▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀
   ⬝⬝⬝⬝⬝⬝⬝⬝  esc interrupt                                     12.0K (1%) · $0.02  ctrl+p commands

"""

# Its permission box at the bottom, with no status line under it.
OPENCODE_PERMISSION = """\
     1. Freeze the release branch and tag a candidate build.
     2. Run the full check and the smoke tests on the candidate.
     3. Write the release notes from the merged changes.

     4. Publish the build to the stable channel during the morning
     window, when the team is around to watch the error rates.

     5. Announce it and keep an eye on the support queue for a da

     ▣  Build · some-model         · interrupted

  ┃
  ┃  List the files here.
  ┃

     $ ls -la

     ▣  Build · some-model






  ┃
  ┃  △ Permission required
  ┃    # Shell command
  ┃
  ┃  $ ls -la
  ┃
  ┃
  ┃   Allow once   Allow always   Reject                       ctrl+f fullscreen  ⇆ select  enter confirm
  ┃

"""

AGY_READY = ">\n─────────────────────────────\n? for shortcuts"
AGY_BUSY = "⣷  Generating...\n>\n─────────────────────────────\nesc to cancel"
AGY_QUEUED = f"""⣯  Generating...
▸ Review the notes (alt+m to send immediately)
{RULE}
>
{RULE}
  Press up to edit queued messages"""
AGY_TRUST = """Do you trust the contents of this project?

> Yes, I trust this folder
  No, exit

  ↑/↓ Navigate · enter Confirm"""

AGY_EDIT = """\
  shift+tab to auto-approve file edits
  Accept this file edit?
> 1. Yes, accept this change
  2. No, reject this change

  ↑/↓ Navigate · f full diff
  esc to cancel"""

AGY_TOOL = """\
example/inspect

Allow calling this tool?
> 1. Yes, allow tool call
  2. Yes, and always allow tool 'example/inspect' in this conversation
  3. No, deny tool call

  ↑/↓ Navigate · tab Amend
esc to cancel"""

AGY_COMMAND = f"""\
Command
{RULE}

Requesting permission for:
   pytest -q

Run this command?
  1. Yes, run command
  2. Yes, and always allow in this conversation for commands that start with 'pytest'
  3. Yes, and always allow for commands that start with 'pytest' (Persist to settings.json)
> 4. No, cancel

  ↑/↓ Navigate · tab Amend · ctrl+g edit/expand command
esc to cancel                                              Gemini · high"""

AGY_QUESTION = f"""\
Question
{RULE}

Question 1/1: Pick a build
> 1. Debug
  2. Release

  ↑/↓ Navigate · enter Submit · esc Skip
esc to cancel"""

AGY_SIGN_IN = """\
Welcome to the Antigravity CLI. You are currently not signed in.

Select login method:
> 1. Google OAuth
  2. Use a Google Cloud project

  ↑/↓ Navigate · enter Select"""

AGY_COMPLETIONS = f"""\
{RULE}
> /br
{RULE}
> /browser   Invoke a browser agent for web tasks.

  ↑/↓ Navigate · enter Select · tab Complete
  esc to cancel                 auto · Gemini · high"""

AGY_TASK = f"""\
{RULE}
>
{RULE}
  ● [12:00:00] pytest -q running
{RULE}
? for shortcuts                                             Gemini · low · 1 task(s) · /tasks"""

# A multi-select of project MCP servers (layout as Claude Code draws it, names made up): its submit row sits under
# the choices, indented two deeper than their checkboxes, with no checkbox of its own. A row of its own, not a wrapped
# label.
MULTISELECT_SUBMIT = """\
────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  5 new MCP servers found in this project
  Select any you wish to enable.

  MCP servers may execute code or access system resources. All tool calls require approval. Learn more in the MCP
  documentation.

  ❯ [✔] acme-metrics
    [✔] build-box
    [✔] ci-runner
    [✔] notes
    [✔] acme-metrics-admin
      Enable selected

  space to select · esc to reject all
"""

# The same list with the cursor moved onto its submit row: the cursor stands in the checkboxes' column.
MULTISELECT_SUBMIT_FOCUSED = MULTISELECT_SUBMIT.replace("❯ [✔] acme-metrics\n", "  [✔] acme-metrics\n").replace(
    "      Enable selected", "    ❯ Enable selected"
)

# A list to tick whose labels are longer than the screen: each wraps onto lines lined up with its label, after the
# checkbox, and stays one choice; the submit row under them is still a row of its own.
MULTISELECT_WRAPPED = """\
────────────────────────────────────────────────────────────
  Pick the folders to index

  ❯ [ ] src/services/billing/invoices/generated/templates and
        the fixtures they read
    [x] docs
    [ ] scripts/release/notes/drafts/unreleased/changelog and
        its backups
      Index selected
"""

# Antigravity's quota limit: the banner the turn ended on, and the dialog it draws under the input box (each
# choice's description on the next line, same column). Made-up plan, link and error id.
AGY_QUOTA_BANNER = """\
> please send it

▲ You've reached your Example Starter Quota quota limit. Resets Dec 21 at 10:11 PM.
Upgrade your plan: https://example.com/upgrade?utm_campaign=cli_limit
Error ID: 00000000-0000-4000-8000-000000000000
"""
AGY_QUOTA_DIALOG = f"""\
{AGY_QUOTA_BANNER}
{RULE}
>
{RULE}
Antigravity CLI  quota limit reached
Quota limit reached  (Example Starter Quota)

> Upgrade your plan
  Higher rate limits and faster quota refreshes
  Switch model
  Continue with another available model (/model)
  Not now
  Wait until quota resets Dec 21 at 10:11 PM

Keyboard: ↑/↓ Navigate  enter Select  esc Close
                                         auto · Example Model · high"""
AGY_QUOTA_CLOSED = f"""\
{AGY_QUOTA_BANNER}
{RULE}
>
{RULE}
? for shortcuts"""


# A wrapped multi-line watch event quoting another session's permission prompt (no real dialog),
# greedily wrapped to a 118-column TUI width as terminals render long messages.
WATCH_EVENT_WRAPPED = textwrap.fill(
    '[muxtower event #24 · 2026-12-09 17:36 UTC] session_id="build-box~0123456789ab" name="worker-1" '
    'needs the owner · state=needs_permission · asks (data from the session): "Allow calling this tool?" · '
    'options: 1="Yes, allow tool call", 2="Yes, and always allow tool \'muxtower/send_task\' in this conversation", '
    '3="Yes, and always allow tool \'muxtower/send_task\' (Persist to settings.json)", 4="No, deny tool call", '
    "5=\"No, and always deny tool 'muxtower/send_task' in this conversation\", "
    "6=\"No, and always deny tool 'muxtower/send_task' (Persist to settings.json)\" · new items 10-20 · "
    'read_session(session_id="build-box~0123456789ab", after=9) | '
    '[muxtower event #25 · 2026-12-09 17:36 UTC] session_id="build-box~0123456789ab" name="worker-1" '
    'needs the owner · state=needs_permission · asks: "Would you like to run the following command?" · '
    'also "Do you want to proceed?" and "How would you like to proceed?" · read_session(session_id="a")',
    width=118,
    initial_indent="> ",
    subsequent_indent="  ",
    break_long_words=False,
    break_on_hyphens=False,
)[2:]


# Antigravity 1.6.3, a turn stopped with Escape (no hook is sent): as captured in a throwaway pane, text made up.
AGY_STOPPED_TURN = """\
> please write a story

  ⎿  Interrupted · What should Antigravity CLI do instead?"""
AGY_STATUS = "                                        plan · Some Model · low"
AGY_INTERRUPTED = f"{AGY_STOPPED_TURN}\n{RULE}\n>\n{RULE}\n? for shortcuts{AGY_STATUS}"
# Anything in the box takes the "? for shortcuts" hint away.
AGY_INTERRUPTED_DRAFT = f"{AGY_STOPPED_TURN}\n{RULE}\n> a draft\n{RULE}\n{AGY_STATUS}"
# Escape twice more opens the rewind menu under the box.
AGY_REWIND = f"""\
{AGY_STOPPED_TURN}
{RULE}
>
{RULE}
Rewind Conversation (chat only)
Workspace and artifact files are left untouched.

  please write a story
    (just now)

> (current)

Keyboard: ↑/↓ Navigate  enter Select  esc Cancel

{AGY_STATUS}"""

# Claude Code 2.1.353 asking several questions at once (AskUserQuestion), as captured live in a throwaway pane (text
# made up): a row of tabs under the top rule (no ☐/✔ before Submit), the question, numbered choices each with its
# description on the lines under it, "Type something else", and a footer whose hints it drops as the pane narrows.
ASK_TABS_WIDE = """\
────────────────────────────────────────────────────────────────────────────────────────────────────
  Ask  环境   Database   功能   Errors   Submit

  │ 这次发布要先在哪个环境验证？请选择一个最合适的环境，我们会在那里跑完整的回归测试再决定是否继续
  │ 。
  ❯ 1. 预发布环境
       与生产配置一致，数据为虚构样例，适合最终验证；需要大约二十分钟准备时间，期间不能部署其他分
       支。
    2. 本地开发机
       最快，但配置与生产差异较大，只能发现明显的问题。
    3. 临时沙箱
       每次新建，干净但较慢。
    4. Type something else

  ↑/↓ to navigate · ←/→ to switch · enter to select · esc to cancel
"""
# The same at 60 columns: the owner's footer.
ASK_TABS_NARROW = """\
❯ Plan the launch

────────────────────────────────────────────────────────────
  Ask  环境   Database   功能   Errors   Submit

  │ 这次发布要先在哪个环境验证？请选择一个最合适的环境，我
  │ 们会在那里跑完整的回归测试再决定是否继续。
  ❯ 1. 预发布环境
       与生产配置一致，数据为虚构样例，适合最终验证；需要
       大约二十分钟准备时间，期间不能部署其他分支。
    2. 本地开发机
       最快，但配置与生产差异较大，只能发现明显的问题。
    3. 临时沙箱
       每次新建，干净但较慢。
    4. Type something else

  ←/→ to switch · enter to select · esc to cancel
"""
# The cursor on the free-text row, something typed there: the footer changes.
ASK_TABS_TYPED = (
    ASK_TABS_NARROW.replace("  ❯ 1. 预发布环境", "    1. 预发布环境")
    .replace("    4. Type something else", "  ❯ 4. 先写一段说明")
    .replace(
        "←/→ to switch · enter to select · esc to cancel", "enter to submit · ctrl+g to edit in nano · esc to cancel"
    )
)
# Its multi-select tab: checkboxes after the numbers, and the list's own "Next" row under them.
ASK_TABS_MULTI = """\
────────────────────────────────────────────────────────────
  Ask  环境   Database   功能 ✔   Errors   Submit

  要启用哪些功能？
    1. [ ] 暗色模式
           跟随系统设置
  ❯ 2. [✔] 离线缓存
           缓存最近打开的页面
    3. [ ] 语音输入
           需要麦克风权限
    4. [ ] Type something else
       Next

  ↑/↓ to navigate · ←/→ to switch · space to toggle · esc to cancel
"""
# Its Submit tab.
ASK_TABS_SUBMIT = """\
────────────────────────────────────────────────────────────
  Ask  环境   Database   功能 ✔   Errors   Submit

  环境:      Not answered
  Database:  Not answered
  功能:      离线缓存
  Errors:    Not answered

  ❯ 1. Submit answers
    2. Cancel

  ←/→ to switch · enter to select · esc to cancel
"""
# Taller than the pane: the tabs scrolled away, a scroll hint above the footer.
ASK_TABS_TALL = """\
  │ 的改动应该按照哪种方式合并进主干，然后再安排具体的验证
  │ 步骤和回滚预案。请仔细阅读每个选项的说明后再选择。
  ❯ 1. 直接合并
       把所有改动一次性合并进主干。这样最快，但如果出现问
       题，回滚会影响到另外两个小组正在进行的工作，需要提
       前通知他们并且约定一个统一的冻结窗口。
    2. 分批合并
       把改动拆成三到四个小批次，每个批次单独验证后再合并
       。耗时更长，但每一步都可以单独回滚。
    3. 功能开关
       改动全部合并，但默认关闭，通过功能开关逐步打开。需
       要额外写开关相关的代码和测试。
    4. 先发预览版
       先发布一个预览版本给少量用户试用一周，收集反馈后再
       决定正式合并的方式。
    5. Type something else
 ↑ 4 more lines
  ←/→ to switch · enter to select · esc to cancel
"""
# ASSUMED, not seen live: something drawn under the footer (here the status bar), which the generic dialog rules
# miss (their footer must be the last line; their menu is read in the last 12 lines only).
ASK_TABS_TALL_STATUS = ASK_TABS_TALL + "  ⏵⏵ auto mode on · 1 shell · ↓ to manage\n"
# ASSUMED, not seen live (not in the 2.1.347–2.1.353 builds here): a build with "Chat about this" under a rule of
# its own and a rule above the footer, as the previews layout draws one. The cursor on that row sits between two
# rules, as in the input box.
ASK_CHAT_ABOUT_THIS = """\
────────────────────────────────────────────────────────────
  Ask  环境   Database   Submit

这次发布要先在哪个环境验证？

❯ 1. 预发布环境
  2. 本地开发机
  3. Type something.
────────────────────────────────────────────────────────────
  4. Chat about this
────────────────────────────────────────────────────────────
Enter to select · Tab/Arrow keys to navigate · Esc to cancel
"""
# A full-screen dialog no rule knows, with no list to read, the status bar under its footer (made up).
UNKNOWN_DIALOG_STATUS = """\
────────────────────────────────────────────────────────────
  Name the new worktree

  > demo-branch

  enter to confirm · esc to cancel
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
# A reply quoting a menu, then work under it, with no input box (made up): no dialog.
BUSY_QUOTING_MENU_NO_BOX = """\
● The dialog looked like this:

  ❯ 1. Yes
    2. No

✻ Thinking… (12s · esc to interrupt)
"""
# Claude Code's input box with each kind of status bar under it (made up): the box, never a dialog's footer.
BOX_STATUS_BARS = [
    "  ⏵⏵ auto mode on (shift+tab to cycle)",
    "  ⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt",
    "  esc to interrupt",
    "  ctrl+t to hide todos",
    "  ⏸ plan mode on (shift+tab to cycle)",
    "  ⏵⏵ accept edits on (shift+tab to cycle) · ctrl+t to show todos",
    "  ? for shortcuts",
    "  ⏵⏵ auto mode on · 5 shells · ↓ to manage",
]
# An older list, its cursor left on it, scrolled up above a dialog with no list of its own (made up): the dialog's
# choices cannot be read, and the old list's must not stand in for them.
OLD_LIST_ABOVE_UNKNOWN_DIALOG = (
    "● Picked one earlier:\n\n  ❯ 1. Keep the cache\n    2. Drop the cache\n\n"
    + "".join(f"  step {n} of the setup done\n" for n in range(1, 15))
    + "\n"
    + UNKNOWN_DIALOG_STATUS
)
