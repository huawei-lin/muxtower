import { listingFrom } from '@/lib/api/listing'
import type { Session } from '@/lib/api/types'
import { RUNTIME_ICONS } from './runtime-icons'

/** What each shipped runtime's spec gives its tmux sessions (runtimes/defaults/*.toml). */
const BY_RUNTIME: Record<string, Partial<Session['capabilities']>> = {
  'claude-code': { bang_commands: true, holds_dialog_input: true, left_backgrounds: true, fresh_start: true, submit_checked: true },
  codex: { linked_thread: true, submit_checked: true }, // no fresh_start: its clear_command waits for a check on a real pane
}

/** Each shipped runtime's `label`, as a daemon copies it onto its sessions (`runtime_label`). */
const LABELS: Record<string, string> = { 'claude-code': 'Claude Code', codex: 'Codex', opencode: 'OpenCode' }

/** A whole session, every field as a daemon lists it (typed: a field the API adds must be given here): a Claude
 *  Code agent muxtower started in tmux, idle, on the machine "build-box", unless told otherwise. For tests and
 *  the demo alike; made-up values only. */
export function wholeSession(fields: Pick<Session, 'id' | 'name' | 'cwd'> & Partial<Session>): Session {
  return {
    runtime: 'claude-code',
    sleeping: false,
    runtime_label: LABELS[fields.runtime ?? 'claude-code'] ?? null,
    runtime_icon: RUNTIME_ICONS[fields.runtime ?? 'claude-code']?.id ?? null,
    source: 'launched',
    machine: 'build-box',
    origin: null,
    tmux_socket: 'muxtower',
    tmux_session: `mxt-${fields.id}`,
    tmux_pane: '%1',
    capabilities: {
      screen: true,
      conversation: true,
      keys: [],
      resize: true,
      terminate: true,
      rename: true,
      archive: true,
      archive_ends: true,
      archive_ends_agent_history: false,
      headless: false,
      place: false,
      images: true,
      resume: false,
      continue_terminal: false,
      bang_commands: false,
      holds_dialog_input: false,
      left_backgrounds: false,
      digits_pick: false,
      submit_checked: false,
      linked_thread: false,
      interrupt: true,
      fresh_start: false,
      fork: false,
      reconfigure: false,
      ...BY_RUNTIME[fields.runtime ?? 'claude-code'],
    },
    alt_screen: false,
    in_background: false,
    terminal_attached: false,
    role: null,
    remote_id: null,
    summary: null,
    reply_summary: null,
    unread: false,
    finished_at: null,
    hidden: false,
    pinned: false,
    notify: 'all',
    auto_read: false,
    placement: null,
    archived_at: null,
    project_auto: false,
    node: null,
    fork_of: null,
    side_chat: false,
    on_host: true,
    offline: false,
    account: null,
    state: 'idle',
    state_source: 'hook',
    matched_rule: null,
    needs_attention: false,
    pending: null,
    last_message: null,
    auto_approve: false,
    can_auto_approve: true,
    queue: 'none',
    held_not_sent: 0,
    context: null,
    listing: listingFrom(fields),
    needs_you: !!fields.needs_attention || !!fields.trigger_approvals?.length,
    created_at: '2026-01-01T08:00:00Z',
    updated_at: '2026-01-01T09:00:00Z',
    ...fields,
  }
}
