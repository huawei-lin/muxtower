import type { InboxItem } from '@/lib/api/types'

/** A project an item can be for: its name and colour (`--color-project-N`, null: none yet). */
export interface InboxProject {
  name: string
  hue: number | null
}

/** What the Inbox needs from the rest of the app, composed by the route: the projects (in the owner's
 *  order) and a session's name by its id (a handed item names who got it). */
export interface InboxDirectory {
  projects: InboxProject[]
  sessionName: (id: string) => string | undefined
}

/** To whom a handed item went: the role it was handed to, else the session by name. */
export function handedTo(item: InboxItem, sessionName: InboxDirectory['sessionName']): string | null {
  const h = item.handed
  if (!h) return null
  return h.to_role || sessionName(h.to_session) || h.to_session
}
