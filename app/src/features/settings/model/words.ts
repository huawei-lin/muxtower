// Plain data, no imports: the service worker's route patterns read it too (`lib/route-pattern.ts`).

/** The settings' categories as this app was built against them (the daemon's `settings/layout.py`): id, title,
 *  what it holds. `APP_LAYOUT` is made from them. */
export const CATEGORIES: [string, string, string][] = [
  ['notifications', 'Notifications', 'What reaches you, and where'],
  ['sessions', 'Sessions', 'How sessions start, end and are found'],
  ['voice', 'Voice', 'Read aloud, dictation and Live'],
  ['teams', 'Teams', 'How your agents work together'],
  ['machines', 'Machines', 'The hub, the computers joined to it, and paired devices'],
  ['security', 'Security', 'Failed sign-ins, pairing and devices revoked'],
  ['device', 'This device', 'What only this phone or browser keeps'],
  ['advanced', 'Advanced', 'Diagnostics, usage and limits'],
]

/** An older hub's rows, without a layout: one category, grouped by their section. */
export const MACHINE_CATEGORY = 'machine'

/** The panels that are pages of their own (`/settings/$category/$page`), behind a row of their group. */
export const SUB_PAGES: readonly string[] = ['dictionary', 'voice-commands', 'car', 'playbook', 'triggers', 'join', 'history']

/** Former sub-pages, now drawn in their group, by the group their old address (in an older notification, a
 *  bookmark) lands on: `/settings/<category>/<page>` → `/settings/<category>?focus=<group>`. */
export const MOVED_PAGES: Readonly<Record<string, string>> = { 'plan-accounts': 'notifications.plan_usage' }

/** Where plan usage's accounts are: Settings › Notifications › Plan usage (the chip's link, its push). */
export const PLAN_USAGE_GROUP = MOVED_PAGES['plan-accounts']
