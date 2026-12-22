import { ApiError } from './client'
import type { CliConfirmation, PairCode } from './types'

/** A pairing code a device asked for: never one that waits (only the muxtower command's does, `CliConfirmation`). */
export function issuedCode(answer: PairCode | CliConfirmation): PairCode {
  if ('state' in answer) throw new Error('the daemon asks for a confirmation first')
  return answer
}

/** What to say of a daemon that gives no code for now, too many asked for (429), with its wait; null: another failure. */
export function codesLimited(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 429) return null
  const wait = error.retryAfter
  if (wait === undefined) return 'too many pairing codes asked for; try again later'
  return `too many pairing codes asked for; try again in ${wait < 120 ? `${wait} s` : `${Math.ceil(wait / 60)} min`}`
}
