/** Pairing by request (`docs/design.md` › Pairing): the QR a waiting device shows, and the short code typed instead.
 *
 *  The QR is `<origin>/pair/approve#r=<id>&s=<approve_secret>&u=<origin>`: everything after `#`, which browsers
 *  never send to a server. `u` says where it was asked; the phone never sends anything there: it asks each daemon
 *  it is paired with itself, at the address it knows. */

export interface RequestTicket {
  id: string
  secret: string
  /** Where the request was made, as the QR says (shown, never called). */
  askedAt?: string
}

/** What a paired device looks a request up by: its QR's ticket, or its short code. */
export type RequestLookup = { ticket: RequestTicket } | { shortCode: string }

export const APPROVE_PATH = '/pair/approve'

export function buildApproveLink(origin: string, id: string, secret: string): string {
  const base = origin.replace(/\/+$/, '')
  const fragment = new URLSearchParams({ r: id, s: secret, u: base })
  return `${base}${APPROVE_PATH}#${fragment.toString()}`
}

/** A ticket from a fragment (`#r=…&s=…`), or none. */
export function parseApproveHash(hash: string): RequestTicket | null {
  const params = new URLSearchParams(hash.replace(/^#/, ''))
  const id = params.get('r')
  const secret = params.get('s')
  if (!id || !secret) return null
  const askedAt = params.get('u') ?? undefined
  return { id, secret, askedAt }
}

/** A ticket from a whole approve link (any origin), as a scanner reads it; none for anything else. */
export function parseApproveLink(text: string): RequestTicket | null {
  const trimmed = text.trim()
  const hashAt = trimmed.indexOf('#')
  if (hashAt < 0) return null
  const before = trimmed.slice(0, hashAt)
  if (!before.replace(/\/+$/, '').endsWith(APPROVE_PATH)) return null
  return parseApproveHash(trimmed.slice(hashAt))
}

/** The daemon's alphabet for codes: no 0/O, no 1/I (`auth/pairing.py`). */
export const CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
export const SHORT_CODE_LENGTH = 8

/** The letters and digits of a typed code that the daemon reads (upper-cased; anything else dropped). */
export const shortCodeChars = (typed: string) =>
  [...typed.toUpperCase()]
    .filter((c) => CODE_ALPHABET.includes(c))
    .join('')
    .slice(0, SHORT_CODE_LENGTH)

/** A typed short code as it is shown: its dash put in after the first four. */
export function formatShortCode(typed: string): string {
  const chars = shortCodeChars(typed)
  return chars.length > 4 ? `${chars.slice(0, 4)}-${chars.slice(4)}` : chars
}

export const isWholeShortCode = (typed: string) => shortCodeChars(typed).length === SHORT_CODE_LENGTH
