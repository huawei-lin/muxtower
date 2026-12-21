import type { RuntimeInfo } from './api/types'

export const AGENTS_OWN = 'agent'
export const AGENT_DEFAULT_LABEL = "Agent's default"

type Mode = NonNullable<RuntimeInfo['permission_modes']>[number]

/** The wire order is the permission ranking. Only the two pickers follow the terminal's display order.
 * Keep a saved custom mode visible so the form never suggests a different permission is in effect. */
export function permissionMenu(modes: Mode[], selected: string, fallback = selected) {
  return modes
    .filter((m) => m.menu_order !== 0 || m.id === selected || m.id === fallback)
    .sort((a, b) => (a.menu_order || Infinity) - (b.menu_order || Infinity))
}
