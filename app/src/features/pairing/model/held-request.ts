import type { PairRequestCreated } from '@/lib/api/types'

/** The request this browser waits on, per daemon address: kept in memory and in sessionStorage (this tab only,
 *  gone with it), so a reload shows the same code instead of making another. Its `waiter_key` reads the answer:
 *  it never goes in a URL, a log or another tab. */
export interface HeldRequest extends PairRequestCreated {
  deviceName: string
}

const memory = new Map<string, HeldRequest>()
const keyOf = (url: string) => `muxtower.pair-request:${url}`

function stored(url: string): HeldRequest | null {
  try {
    const text = sessionStorage.getItem(keyOf(url))
    return text ? (JSON.parse(text) as HeldRequest) : null
  } catch {
    return null
  }
}

/** The request held for `url`, unless it expired by `now`. */
export function heldRequest(url: string, now = Date.now()): HeldRequest | null {
  const found = stored(url) ?? memory.get(url)
  if (!found || typeof found.waiter_key !== 'string' || Date.parse(found.expires_at) <= now) {
    dropRequest(url)
    return null
  }
  memory.set(url, found)
  return found
}

export function holdRequest(url: string, request: HeldRequest) {
  memory.set(url, request)
  try {
    sessionStorage.setItem(keyOf(url), JSON.stringify(request))
  } catch {
    // Private mode or full: memory still holds it for this page.
  }
}

export function dropRequest(url: string) {
  memory.delete(url)
  try {
    sessionStorage.removeItem(keyOf(url))
  } catch {
    // nothing kept there
  }
}
