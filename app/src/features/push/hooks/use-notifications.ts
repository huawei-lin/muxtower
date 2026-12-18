import { useRouter } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'
import type { Session } from '@/lib/api/types'
import type { PushClickRecord } from '@/lib/push-click'
import { takePushClicks } from '@/lib/push-click-store'
import { onResume } from '@/lib/resume'
import { APP_VERSION } from '@/lib/app-update'
import { logPush, pushRecord } from '@/lib/push-log'
import { noteTags, readTags, stillShown, type TagRecord } from '@/lib/shown-tags'
import { clearTags, isQuiet, isSessionTag, quietText, shownAt, type ShownNotification } from '@/lib/sw-notifications'
import { appRecord, postClicks } from '../api/report-clicks'
import { postPushLog } from '../api/report-push-log'
import { pushSupport } from '../api/use-push'

/** How long after a click the app posts the service worker's own record of it (kept in IndexedDB), by
 *  then complete (`ACK_MS` plus `FOCUS_MS`, and some). */
const KEPT_AFTER_MS = 3000

interface NavigateMessage {
  type?: string
  url?: unknown
  click?: PushClickRecord
}

/** A notification tapped while the app is open: the service worker asks the app to go there (it cannot
 *  navigate a page it does not control), and the app goes, without reloading, and says so on the port the
 *  message came with (else the worker falls back: `lib/push-click.ts`). Both sides' records of the click
 *  are posted to the daemon: the worker's from IndexedDB, at start and after a click. */
export function useNotificationClicks(onNavigate?: (url: string) => void) {
  const router = useRouter()
  const latestOnNavigate = useRef(onNavigate)
  useEffect(() => {
    latestOnNavigate.current = onNavigate
  }, [onNavigate])
  useEffect(() => {
    if (!('serviceWorker' in navigator)) return
    const workers = navigator.serviceWorker
    let later: ReturnType<typeof setTimeout> | undefined
    const postKept = () => void takePushClicks().then((records) => postClicks(records))
    const message = (e: MessageEvent) => {
      const data = e.data as NavigateMessage | null
      if (data?.type !== 'navigate' || typeof data.url !== 'string') return
      const from = location.pathname
      latestOnNavigate.current?.(data.url)
      router.history.push(data.url)
      e.ports[0]?.postMessage({ type: 'navigated' })
      if (data.click) void postClicks([appRecord(data.click, from, import.meta.env.BASE_URL)], data.url)
      clearTimeout(later)
      later = setTimeout(postKept, KEPT_AFTER_MS)
    }
    workers.addEventListener('message', message)
    // Messages from a service worker wait in a queue that addEventListener does not open (onmessage or
    // the document's load does); opened here, a tap that starts the app is not held until then.
    workers.startMessages?.()
    postKept() // clicks no window answered, kept since the last start
    return () => {
      clearTimeout(later)
      workers.removeEventListener('message', message)
    }
  }, [router])
}

/** Whether daemon `daemonId`'s session `sessionId` is settled (seen and answered), by what the app knew
 *  of it at `since` (epoch ms) or later; undefined when it knows nothing that recent. */
export type Settled = (daemonId: string, sessionId: string, since: number) => boolean | undefined

/** Whether a notification of `sessionId` can go, by a daemon's list as the app last had it (`known`): the
 *  session is settled (seen and answered), archived, or gone from a list newer than the notification;
 *  undefined when the app knows nothing that recent. */
export function settledIn(
  known: { updatedAt: number; sessions: Session[] } | undefined,
  sessionId: string,
  since: number,
  settled: (session: Session) => boolean,
): boolean | undefined {
  if (!known || known.updatedAt < since) return undefined
  const session = known.sessions.find((s) => s.id === sessionId)
  return session === undefined || Boolean(session.archived_at) || settled(session)
}

/** Closes this device's notifications of sessions that are settled: whenever what the app knows of its
 *  sessions changes (`version`), and whenever it comes back (`onResume`: shown again, also from the
 *  back-forward cache, focused, back online), as an installed app is mostly resumed, not started. Only by
 *  news newer than a notification: a list from before it came cannot say it has been seen (the refetch on
 *  resume brings one, and its `version` sweeps again). */
export function useCloseSettledNotifications(settled: Settled, version: unknown) {
  const latest = useRef(settled)
  latest.current = settled

  useEffect(() => {
    const timer = setTimeout(() => void closeSettled(latest.current), 300) // a burst of updates: once
    return () => clearTimeout(timer)
  }, [version])

  useEffect(() => onResume(() => void closeSettled(latest.current)), [])
}

/** Keep a freshly shown "done" notification visible briefly so a session already open on screen does not
 *  dismiss its own completion banner before the owner sees it. */
export const DONE_CLOSE_GRACE_MS = 15_000

const isRecentDone = (n: ShownNotification | undefined, now: number) => {
  if (!n) return false
  const data = n.data as { kind?: unknown } | null | undefined
  const at = shownAt(n)
  return data?.kind === 'done' && at !== null && now - at < DONE_CLOSE_GRACE_MS
}

/** What the app closes on one registration (a daemon's): the notifications it lists, and those this device
 *  showed and never closed that it no longer lists (`lib/shown-tags.ts`: still on screen, maybe, as Chromium
 *  forgets them), whose session is settled (never a notice of the daemon's own); and any quiet notice the worker left (`clearTags`), as the app
 *  is open now. Tags with when each came. */
export function settledTags(
  listed: readonly ShownNotification[],
  ledger: readonly TagRecord[],
  settled: Settled,
  now = Date.now(),
): string[] {
  const since = new Map<string, number | null>()
  const byTag = new Map(listed.map((n) => [n.tag, n]))
  for (const r of ledger) since.set(r.tag, r.at)
  for (const n of listed) since.set(n.tag, shownAt(n))
  const quiet = new Set(listed.filter(isQuiet).map((n) => n.tag))
  return [...since].flatMap(([tag, at]) => {
    if (quiet.has(tag)) return [tag]
    // The daemon's own notices (a login, a limit, an Inbox item…) go only when the daemon names them: the
    // app cannot tell from its sessions whether their trouble is over.
    if (!isSessionTag(tag)) return []
    if (isRecentDone(byTag.get(tag), now)) return []
    const colon = tag.indexOf(':') // `${daemonId}:${sessionId}`, as the service worker tags them
    return colon > 0 && at && settled(tag.slice(0, colon), tag.slice(colon + 1), at) ? [tag] : []
  })
}

async function closeSettled(settled: Settled) {
  if (pushSupport() !== 'ok' || document.visibilityState !== 'visible') return
  const base = import.meta.env.BASE_URL
  for (const registration of await navigator.serviceWorker.getRegistrations()) {
    const scope = registration.scope
    const [listed, ledger] = await Promise.all([registration.getNotifications(), readTags(scope)])
    const asked = settledTags(listed, stillShown(ledger), settled)
    if (!asked.length) continue
    // The same way as the worker: shown again under its tag, then closed, so one Chromium forgot (or one from
    // before a browser restart, which close() alone leaves) goes too. The app is open: none has to stay.
    const outcome = await clearTags(registration, asked, {
      known: ledger,
      notice: { ...quietText(), url: base, icon: `${base}icon-192.png`, badge: `${base}badge-96.png` },
    })
    await noteTags(scope, outcome.closed, false)
    await logPush(pushRecord('sweep', { scope, version: APP_VERSION }, outcome))
    void postPushLog()
  }
}
