import type { Scene } from '../world'
import { HOME, ago, demoSession, prompt, reply, tool } from './session'
import { talk } from './talk'
import { longLaunch } from './long-launch'

/** A conversation over four days (the Claude desktop app, so no terminal): its days and pauses show as
 *  times between the messages. Minutes before the demo was opened. */
const T = { thu: 5438, sun: 806, today: 88 }

const ITEMS = [
  prompt(1, { text: 'Plan the launch of the new pricing page: what has to ship, and in what order?', at: ago(T.thu) }),
  tool(2, { tool_name: 'Read', text: 'docs/pricing/brief.md', status: 'done', at: ago(T.thu - 1) }),
  tool(3, { tool_name: 'Grep', text: 'pricing', status: 'done', at: ago(T.thu - 1) }),
  reply(4, {
    text: 'Three parts, in this order: the plans API (prices per region), the page itself, then the announcement. The API blocks the rest, so I would start there.',
    at: ago(T.thu - 3),
  }),
  prompt(5, { text: 'Good. Write that up as a checklist in docs/launch.md.', at: ago(T.thu - 5) }),
  tool(6, { tool_name: 'Write', text: 'docs/launch.md', status: 'done', at: ago(T.thu - 6) }),
  reply(7, { text: 'Done: **docs/launch.md** has 11 items under the three parts, each with an owner left blank.', at: ago(T.thu - 7) }),
  prompt(8, { text: 'The plans API landed. What is left before the page?', at: ago(T.sun) }),
  tool(9, { tool_name: 'Bash', text: 'gh pr list --state merged --limit 5', status: 'done', at: ago(T.sun - 1) }),
  reply(10, { text: 'Only the regional price table: the API serves it, but the page still reads the old constants.', at: ago(T.sun - 2) }),
  prompt(11, { text: 'Switch the page to the API and keep the old table as a fallback.', at: ago(T.sun - 34) }),
  tool(12, { tool_name: 'Edit', text: 'src/pricing/page.tsx', status: 'done', at: ago(T.sun - 35) }),
  tool(13, { tool_name: 'Bash', text: 'npm test -- pricing', status: 'done', at: ago(T.sun - 36) }),
  reply(14, {
    text: 'The page reads prices from the API now, falling back to the table when it is down. 18 tests pass.',
    at: ago(T.sun - 37),
  }),
  prompt(15, { text: 'Draft the announcement post.', at: ago(T.today) }),
  tool(16, { tool_name: 'Write', text: 'docs/announcement.md', status: 'done', at: ago(T.today - 2) }),
  reply(17, {
    text: 'A draft is in **docs/announcement.md**: what changes, the new prices per region, and a line on existing customers keeping theirs for a year.',
    at: ago(T.today - 3),
  }),
  prompt(18, { text: 'Shorter, and lead with the free tier.', at: ago(9) }),
  reply(19, { text: 'Cut to 140 words, opening with the free tier.', at: ago(7) }),
]

/** Planning a launch with Claude over several days. */
export function launch(long = 0): Scene {
  const items = long > ITEMS.length ? longLaunch(long, ITEMS) : ITEMS
  return {
    session: demoSession({
      id: 'plan-launch',
      name: 'Plan the launch',
      cwd: `${HOME}/code/web-app`,
      source: 'remote_control',
      tmux_socket: null,
      tmux_session: null,
      tmux_pane: null,
      remote_id: 'cse_launch',
      capabilities: {
        screen: false,
        conversation: true,
        keys: [],
        resize: false,
        terminate: false,
        rename: true,
        archive: true,
        archive_ends: false,
        archive_ends_agent_history: false,
        headless: false,
        place: false,
        images: false,
        resume: false,
        continue_terminal: false,
        bang_commands: false,
        holds_dialog_input: false,
        left_backgrounds: false,
        digits_pick: false,
        submit_checked: false,
        linked_thread: false,
        interrupt: false,
        fresh_start: false,
        fork: false,
        reconfigure: false,
      },
      origin: 'claude_desktop',
      state_source: 'remote',
      git: { repo: `${HOME}/code/web-app`, worktree: `${HOME}/code/web-app`, branch: 'main', remote: 'acme/web-app' },
      project: 'acme/web-app',
      project_auto: true,
      project_source: 'git remote',
      project_anchor: `${HOME}/code/web-app`,
      last_message: 'Cut to 140 words, opening with the free tier.',
      created_at: ago(T.thu + 1),
      updated_at: ago(7),
    }),
    history: [],
    footer: [],
    items,
    reply: talk(null, Math.max(30, items.at(-1)!.seq + 1)),
  }
}
