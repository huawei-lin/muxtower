import type { PairSourceKind } from '@/lib/api/types'

/** How the phone says where a request came from (`source_kind`), and in what tone: the daemon's own `caution`
 *  words go under it when it sends them. A kind this app does not know reads as the internet: the most careful. */
export const SOURCE_WORDS: Record<PairSourceKind, { label: string; short: string; tone: 'info' | 'warning' | 'error' }> = {
  this_machine: { label: 'From the computer muxtower runs on', short: 'This computer', tone: 'warning' },
  private: { label: 'From your network', short: 'Your network', tone: 'info' },
  tailnet: { label: 'From your tailnet', short: 'Your tailnet', tone: 'info' },
  internet: { label: 'From the internet', short: 'The internet', tone: 'error' },
}

export const sourceWords = (kind: string) => SOURCE_WORDS[kind as PairSourceKind] ?? SOURCE_WORDS.internet

/** A request from the internet asks for the 4 digits typed, not just compared: the phone hides them, so only
 *  someone looking at the other screen can allow it. Unknown kinds too. */
export const needsDigits = (kind: string) => !(kind in SOURCE_WORDS) || kind === 'internet'

export const clockLeft = (ms: number) => {
  const s = Math.max(0, Math.ceil(ms / 1000))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

export function askedAgo(createdAt: string, now: number) {
  const minutes = Math.floor((now - Date.parse(createdAt)) / 60_000)
  return minutes < 1 ? 'just now' : minutes === 1 ? 'a minute ago' : `${minutes} minutes ago`
}
