import { listingOf } from '@/lib/api/listing'
import type { Session } from '@/lib/api/types'

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

/** A machine's sessions in Settings › Machines: those not archived (listed, hidden or interrupted: they are still
 *  on it), then the archived ones, left out when there are none. `archived` undefined or null: a daemon older
 *  than the split, whose count holds every session, said as it is given. */
export const machineSessions = (sessions: number, archived?: number | null) =>
  archived ? `${count(sessions, 'session')} · ${archived} archived` : count(sessions, 'session')

/** The same counts for the sessions a daemon lists itself, read as it lists them (`listing`). */
export function countsOf(sessions: Partial<Pick<Session, 'listing' | 'archived_at' | 'hidden'>>[]) {
  const archived = sessions.filter((s) => listingOf(s) === 'archived').length
  return { sessions: sessions.length - archived, archived }
}
