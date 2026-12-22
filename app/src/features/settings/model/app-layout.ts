import type { GroupView, SettingsLayout } from '@/lib/api/types'
import { CATEGORIES } from './words'

/** The settings page's categories and groups as this app was built against them (the daemon's
 *  `settings/layout.py`): what the page uses where its hub sends none (an older hub, or none paired yet), so
 *  this device's own groups (its daemons, the app, diagnostics) always have a place. The demo hub serves it. */
const GROUPS: [string, string, Partial<GroupView>?][] = [
  ['notifications.device', 'This device'],
  ['notifications.plan_usage', 'Plan usage', { panels: ['plan-accounts'] }],
  ['notifications.agent_started', 'Sessions an agent starts'],
  ['notifications.updates', 'Updates'],
  ['sessions.new', 'New sessions', { mixed: true }],
  ['sessions.restart', 'After a restart'],
  ['sessions.archive', 'Archive'],
  ['sessions.search', 'Search', { panels: ['search-status'] }],
  ['sessions.remote_control', 'Remote Control'],
  ['sessions.codex', 'Codex'],
  ['sessions.attachments', 'Attachments'],
  ['sessions.list', 'Session list', { panels: ['vendor-marks'] }],
  ['voice.read_aloud', 'Read aloud', { panels: ['tts-status'], mixed: true }],
  ['voice.dictation', 'Dictation', { panels: ['dictionary'] }],
  ['voice.live', 'Live mode', { panels: ['voice-commands', 'car'] }],
  ['teams.playbook', 'Playbook', { panels: ['playbook'] }],
  ['teams.triggers', 'Triggers', { panels: ['triggers'] }],
  ['teams.concierge', 'Concierge'],
  ['teams.inbox', 'Todo'],
  ['teams.together', 'Working together'],
  ['machines.list', 'Machines', { panels: ['machines', 'join'] }],
  ['machines.devices', 'Phones and browsers', { panels: ['devices'] }],
  ['security.history', 'Security history', { panels: ['history'] }],
  ['device.app', 'App', { panels: ['install'] }],
  ['device.daemons', 'Daemons on this device', { panels: ['daemons-here'] }],
  ['device.connections', 'How this device reaches each daemon', { panels: ['connections'] }],
  ['device.live', 'Live'],
  ['advanced.diagnostics', 'Diagnostics', { panels: ['diagnostics', 'push-log'] }],
  ['advanced.usage', 'Machine usage', { panels: ['usage'] }],
  ['advanced.alerts', 'Usage alerts'],
  ['advanced.locked', 'Set by the config file', { panels: ['locked'] }],
  ['advanced.other', 'Other', { help: 'settings this hub does not know, from a newer computer joined to it' }],
]
export const APP_LAYOUT: SettingsLayout = {
  categories: CATEGORIES.map(([id, title, help]) => ({ id, title, help })),
  groups: GROUPS.map(([id, title, more]) => ({ id, title, category: id.split('.')[0], help: '', panels: [], mixed: false, ...more })),
}
