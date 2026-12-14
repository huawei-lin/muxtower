import type { CliConfirmation, PairCode } from './types'

/** A pairing code a device asked for: never one that waits (only the muxtower command's does, `CliConfirmation`). */
export function issuedCode(answer: PairCode | CliConfirmation): PairCode {
  if ('state' in answer) throw new Error('the daemon asks for a confirmation first')
  return answer
}
