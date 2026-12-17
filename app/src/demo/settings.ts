import type { MachineSettings, SettingView } from '@/lib/api/types'
import { APP_LAYOUT } from '@/features/settings/model/app-layout'

type Row = Omit<SettingView, 'source' | 'pending' | 'value'> & { value?: unknown; file?: boolean }
// Each row's group on the page, as the daemon's catalog places it (`settings/catalog.py`).
const GROUP: Record<string, string> = {
  'notify.agent_started': 'notifications.agent_started',
  'sessions.steer': 'sessions.new',
  'recovery.mode': 'sessions.restart',
  'concierge.enabled': 'teams.concierge',
  'concierge.runtime': 'teams.concierge',
  'concierge.model': 'teams.concierge',
  'concierge.remote_control': 'teams.concierge',
  'summaries.provider': 'voice.read_aloud',
  'summaries.min_chars': 'voice.read_aloud',
  'asr.provider': 'voice.dictation',
  'asr.language': 'voice.dictation',
  'usage.cpu_percent': 'advanced.alerts',
  'usage.rss_mb': 'advanced.alerts',
  'plan_usage.enabled': 'notifications.plan_usage',
  'triggers.start_mode': 'teams.triggers',
}
const row = (key: string, section: string, label: string, kind: SettingView['kind'], applies: SettingView['applies'],
  fallback: unknown, more: Partial<Row> = {}): Row => ({ key, section, label, kind, applies, default: fallback, help: '', choices: [], hub_only: /^(notify|triggers|listen|tts|plan_usage)\.|^sessions\.steer$/.test(key),
  group: GROUP[key] ?? '', more: false, switch_off: null, switch_on: null, hidden: false, offer: false, switch_none: '', ...more }) // prettier-ignore

/** A daemon's feature settings, as `GET /v1/settings` lists them (one set by its config file). */
const ROWS: Row[] = [
  row('notify.agent_started', 'Notifications', 'Sessions started by an agent', 'choice', 'now', 'needs', {
    choices: ['needs', 'all', 'off'],
    choice_labels: ['When it needs me', 'Like any session', 'Silent'],
    help:
      'Set as each one starts (its menu changes it later). When it needs me: an approval, a question, a plan, an error; ' +
      'its finished turns are marked read. Silent: no notification, turns marked read',
  }),
  row('sessions.steer', 'Messages', 'Steer while working', 'bool', 'now', false, {
    help:
      "send messages into a running turn using each agent's steer shortcut (Claude Code: ctrl+x ctrl+s, " +
      'Antigravity: alt+m, Codex: enter), falling back to normal send; off: queue until the current step finishes (Codex: tab)',
  }),
  row('recovery.mode', 'After a restart', 'Interrupted sessions', 'choice', 'now', 'ask', {
    choices: ['ask', 'auto', 'off'],
    help: 'ask: listed to start again; auto: started again at once; off: let go',
  }),
  row('concierge.enabled', 'Concierge', 'Concierge', 'bool', 'now', false, {
    help:
      'One assistant you talk to instead of each session. It uses your plan only when it works: when you talk to it, ' +
      'watch a session, take a task, or check your Inbox weekly.',
  }),
  row('concierge.runtime', 'Concierge', 'Runs on', 'choice', 'now', '', {
    choices: ['', 'claude-code'],
    choice_labels: ['Automatic', 'Claude Code'],
    help:
      'Automatic: the first agent here that can host it. Fixed while its model is set in the config file. ' +
      'Applies at once: the concierge starts again.',
    hidden: true,
  }),
  row('concierge.model', 'Concierge', 'Model', 'text', 'now', '', {
    help: "E.g. sonnet or opus; empty: its agent's usual one. Applies at once: the concierge starts again.",
  }),
  row('concierge.remote_control', 'Concierge', 'Also reachable from the Claude apps', 'bool', 'now', true, {
    help: 'Applies at once: the concierge starts again.',
    more: true,
  }),
  row('summaries.provider', 'Summaries', 'Summarize replies with', 'choice', 'now', 'off', {
    choices: ['off', 'claude-code', 'codex'],
    choice_labels: ['Off', 'Claude Code', 'Codex'],
    switch_off: 'off',
    switch_on: 'claude-code',
    value: 'claude-code',
    file: true,
  }),
  row('summaries.min_chars', 'Summaries', 'Summarize replies longer than (characters)', 'number', 'restart', 400, { more: true }),
  row('asr.provider', 'Voice input', 'Speech recognition', 'choice', 'restart', 'off', {
    choices: ['off', 'groq', 'openai'],
    value: 'groq',
    file: true,
    help: 'Its API key is set in the config file',
  }),
  row('asr.language', 'Voice input', 'Language', 'text', 'restart', '', { help: 'E.g. zh; empty: detected per recording', more: true }),
  row('usage.cpu_percent', 'Usage alerts', 'CPU above (% of one core, 1 min)', 'number', 'now', 20),
  row('usage.rss_mb', 'Usage alerts', 'Memory above (MB)', 'number', 'now', 500),
  row('plan_usage.enabled', 'Plan usage', 'Read Claude, Codex, and Antigravity plan usage', 'bool', 'now', true, {
    help: 'Every machine reads the plans its own CLIs are signed into, every 5 minutes; off: no machine reads them',
  }),
  row(
    'triggers.start_mode',
    'Triggers',
    'Sessions a trigger starts: permission mode',
    'per_runtime',
    'now',
    { 'claude-code': 'auto', codex: 'on-request' },
    {
      help: 'Per agent; never above its New sessions default unless agents may start sessions above it',
      runtime_choices: {
        'claude-code': ['plan', 'default', 'acceptEdits', 'auto', 'bypassPermissions'],
        codex: ['untrusted', 'on-request', 'full-auto', 'full-access'],
      },
    },
  ),
]

/** What the demo daemon keeps: changes from the page, over the defaults; the file's stay. */
export class DemoSettings {
  private readonly changed = new Map<string, unknown>()

  list(machine: string): MachineSettings {
    const settings = ROWS.map(({ file, value, ...r }): SettingView => {
      const mine = this.changed.has(r.key)
      const now = file ? value : mine ? this.changed.get(r.key) : r.default
      return { ...r, value: now, source: file ? 'config_file' : mine ? 'app' : 'default', pending: r.applies === 'restart' && mine }
    })
    return { machine, settings, layout: APP_LAYOUT }
  }

  /** A setting's value now. */
  value(key: string): unknown {
    const r = ROWS.find((x) => x.key === key)
    return r?.file ? r.value : this.changed.has(key) ? this.changed.get(key) : r?.default
  }

  change(values: Record<string, unknown>): string | null {
    for (const key of Object.keys(values)) {
      const r = ROWS.find((x) => x.key === key)
      if (!r) return `${key} is not a setting the app changes`
      if (r.file) return `${key} is set in the config file; change it there`
    }
    for (const [key, value] of Object.entries(values)) {
      if (value === null || value === '') this.changed.delete(key)
      else this.changed.set(key, value)
    }
    return null
  }
}
