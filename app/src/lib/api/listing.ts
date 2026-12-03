import type { Listing, Session } from './types'

type Marks = Partial<Pick<Session, 'archived_at' | 'hidden'>>

/** What a daemon makes of a session's marks (`Session.listing`): for one that does not say it (a hub older than
 *  0.1.249, the first to send it), for a mark shown before the daemon answers, and for made-up sessions. */
export const listingFrom = (marks: Marks): Listing => (marks.archived_at ? 'archived' : marks.hidden ? 'hidden' : 'listed')

/** How a session is listed, as its daemon says. */
export const listingOf = (session: Marks & { listing?: Listing }): Listing => session.listing ?? listingFrom(session)
