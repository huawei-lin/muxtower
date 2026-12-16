# Teams, MCP and the concierge

[README](../README.md) · [Install](install.md) · [Web app](web-app.md) · [More than one computer](multi-machine.md) · [Teams](teams.md) · [Agents](agents.md) · [Configuration](configuration.md) · [Security](security.md) · [Design](design.md)

Sessions can work as a team. Each has a **role** (a short label of a few words, such as "tech lead" or "g2 worker", set by you or by the agents) with a **note** (what it does, its scope and its rules) and a **project** (worked out once from its git remote or folder, or set). A team is every session of one project, on whichever machine it runs.

- `my_team` tells a session who it is and who works with it: each teammate's role, machine, state, folder and branch, and the tasks it was sent last.
- `send_task` hands work to a teammate: `to` is a role in your project, `role@project` for another project, a session id, or `concierge` for the concierge (whatever you named it; the hub's, from a node). It arrives headed `[muxtower task from <you>]`; while the receiver waits on a prompt it is queued, and every task is kept on record. This is the default way to write to a teammate.
- `send_message` types into a session at once: only to answer the prompt it is stopped on, send a slash command, or pass on your own words. It arrives headed `[muxtower message from <sender>]`, so no agent's text passes for yours.
- `watch_session` tells the calling session when another one finishes a turn, needs you, or ends.
- Triggers: ask a session to watch something ("watch acme/web for releases; when one comes out, read its notes and list what breaks for us"). Triggers are for events from outside muxtower (a mail, a price, a CI webhook, a file appearing), not for agents to hand each other work: that is `send_task`. It calls `create_trigger(name, instruction)`, then writes and runs its own watcher (cron, systemd) that calls `muxtower trigger NAME --data -` when it finds something, with a small JSON object such as `{"id": "v2.0.0", "url": "https://example.com/releases/v2.0.0"}` (the `id` skips a repeat within 7 days). Each event comes back to that session as a task: your instruction, then the event as data (you can aim it at another session or a role in its Edit before approving it). It fires only after you approve it: your devices get a notification that opens the session that made it, which needs you until you answer: a card there shows the trigger to approve, reject or edit (fix its instruction, then approve it). An agent's trigger takes at most 60 events an hour, a session has at most 3 waiting for you at once. `list_triggers` and `change_trigger` (pause, resume, delete) see only the session's own. More: [design.md › Triggers](design.md#triggers).
- When two sessions write in the same git worktree at once, both are told (a mark in the app, a line in `my_team`), so one commit does not take the other's unfinished change along.
- Across machines, all of this goes through the hub, which sees every session; a node without its hub changes no team data.

Agents set this up themselves with MCP; you can set a session's role and project from the app (Team). More: [design.md › Teams](design.md#teams).

## Todo

Open **Todo** to review tasks across projects. Set a due date for a push reminder, or choose a session or project role to take the task now or when it falls due. If the session or role is gone when the task falls due, the hub leaves it open and notifies you.

An ordinary session on the hub or a connected node can call `add_todo(text)` through its own muxtower MCP connection. For example, `add_todo("Review the refund flow before launch")` adds one open task to that session's project on the hub. The session supplies only the text. This grants no access to list, read, edit, close, schedule or delegate Todo items. The concierge keeps its separate management tools.

If a running agent cannot see `add_todo` after an upgrade, refresh the client's MCP tool list (`tools/list`) or reconnect its muxtower MCP server. If the client loads tools only at startup, open a new managed session. Check that both the hub and the session's machine have the update.

## MCP

`/v1/mcp` offers muxtower's sessions as MCP tools (list, read, message, approve, deny, interrupt, start, watch) to any MCP client with a device token, e.g. `claude mcp add --transport http muxtower https://<daemon>/v1/mcp --header "Authorization: Bearer <token>"`.

## OpenCode team members

An OpenCode session muxtower starts gets the same team tools (`my_team`, `send_task`, …) through its MCP configuration ([agents.md › OpenCode](agents.md#agents)), and its first prompt as `--prompt`. A teammate can start one with a role and its task:

```
start_session(runtime="opencode", role="reviewer", prompt="Review the launch change on this branch and send_task your findings to the lead.")
```

Install and configure `opencode` on that machine first. muxtower links to the API each OpenCode it starts serves, so it knows when the agent works or waits on a prompt: a task sent to it waits until it is free, and goes to it whole. Read it with `read_session` or its terminal.

## The concierge

With `concierge.enabled` (on by default on a fresh hub where an agent that can host it is signed in; an upgraded install keeps it off until you turn it on), muxtower keeps its own session wired to these tools (Claude Code's, or another agent whose runtime file says it can host it): talk to it (from the glasses, the apps, or Remote Control) and it relays to, reports on and answers for your other sessions. It has muxtower's tools only: no shell, files or web, so to see a file or run something it asks the session that works there.

## The stream

The stream (`/v1/stream`) can send a screen as patches on the one before (`encoding: "lines"`, [design.md › Screens as patches](design.md#screens-as-patches)); a client of your own can ignore that and gets whole screens.
