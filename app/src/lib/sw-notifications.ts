/** How the service worker takes notifications away (`sw.ts`), apart from it so it can be tested. */
import { PLAN_USAGE_GROUP } from '../features/settings/model/words'

/** What the service worker sees of a notification it shows. */
export interface ShownNotification {
  tag: string
  timestamp?: number
  data?: unknown
  close: () => void
}

export interface NotificationRegistration {
  getNotifications: (filter?: { tag?: string }) => Promise<ShownNotification[]>
  showNotification: (title: string, options?: NotificationOptions) => Promise<void>
}

/** A session's notification: one per session of a daemon (`ref`), replaced in place by the next. */
export const sessionTag = (ref: string, sessionId: string) => `${ref}:${sessionId}`

/** The daemon's own notices (`PushPayload.kind` on the daemon): shown under `${ref}:${kind}`, or for a Todo
 *  item, a trigger, a trigger waiting for approval, a plan's account, a session's failed fresh start, a session
 *  that ended on its own (`ended`: told no at its trust prompt), a folder muxtower trusted for the owner or a team
 *  task to a session that could not be delivered (`undelivered`) `${ref}:inbox:<id>`, `${ref}:trigger:<name>`,
 *  `${ref}:trigger_approval:<name>`, `${ref}:plan_usage:<provider>:<key>`, `${ref}:fresh_start:<session>`,
 *  `${ref}:ended:<session>`, `${ref}:team_trust:<session>`, `${ref}:undelivered:<session>`; cleared only when the daemon names them. */
export const NOTICE_KINDS = [
  'login',
  'recovery',
  'trigger',
  'trigger_approval',
  'inbox',
  'plan_usage',
  'fresh_start',
  'ended',
  'team_trust',
  'undelivered',
] as const
export type NoticeKind = (typeof NOTICE_KINDS)[number]
/** A push's kind: a session's (`attention`, `done`), a notice of the daemon's own, or a clear. */
export type PushKind = 'attention' | 'done' | NoticeKind | 'clear'

/** Whether a tag is a session's (`${ref}:${sessionId}`), not one of the daemon's own notices or news. */
export function isSessionTag(tag: string): boolean {
  const colon = tag.indexOf(':')
  if (colon <= 0) return false
  const head = tag.slice(colon + 1).split(':')[0]!
  return head !== 'news' && !(NOTICE_KINDS as readonly string[]).includes(head)
}

/** What the worker reads of a push to tag it and to know where a tap goes. */
export interface PushRef {
  session_id?: string | null
  kind?: PushKind
  trigger?: string | null
  /** A Todo item a push of kind `inbox` is about (one notification per item). */
  inbox_item?: number | null
  /** The account a push of kind `plan_usage` is about (`<provider>:<key>`: one notification per account). A
   *  daemon too old to say it: every account's under one tag. */
  plan_account?: string | null
}

const inboxItemOf = (data: PushRef) => (data.kind === 'inbox' && typeof data.inbox_item === 'number' ? data.inbox_item : null)

/** The tag a push is shown under: its session's; else one per Todo item, per trigger or per plan's account
 *  (the newest replaces the last); else one per kind of the daemon's own news. A failed fresh start names its
 *  session but has a tag of its own, so it neither replaces that session's notification nor goes with it; so does
 *  a folder muxtower trusted for the owner (`team_trust`), and a task to it not delivered (`undelivered`). */
export function pushTag(ref: string, data: PushRef): string {
  const item = inboxItemOf(data)
  // A trigger's, before its session's: an approval names the session that made it, and is no news of that session.
  if ((data.kind === 'trigger' || data.kind === 'trigger_approval') && data.trigger) return `${ref}:${data.kind}:${data.trigger}`
  const ofSession = ['fresh_start', 'ended', 'team_trust', 'undelivered'] as const
  if (ofSession.some((kind) => data.kind === kind) && data.session_id) return `${ref}:${data.kind}:${data.session_id}`
  if (data.session_id) return sessionTag(ref, data.session_id)
  if (item !== null) return `${ref}:inbox:${item}`
  if (data.kind === 'plan_usage' && data.plan_account) return `${ref}:plan_usage:${data.plan_account}`
  return sessionTag(ref, data.kind ?? 'news')
}

/** Where a tap on it goes, under the app's base path: the session (for a trigger waiting for approval, the session
 *  that made it, where its card is); Todo, with that item shown; a plan's limit, Settings › Notifications › Plan usage; else
 *  the app (a session that ended on its own is no longer there to open). */
export function pushUrl(base: string, ref: string, data: PushRef): string {
  const item = inboxItemOf(data)
  if (data.kind === 'ended') return base
  if (data.session_id) return `${base}d/${encodeURIComponent(ref)}/s/${encodeURIComponent(data.session_id)}`
  if (item !== null) return `${base}inbox?item=${item}`
  if (data.kind === 'plan_usage') return `${base}settings/notifications?focus=${PLAN_USAGE_GROUP}`
  return base
}

/** What a clear found and did (`lib/push-log.ts` keeps it): tags and times only. */
export interface CloseOutcome {
  /** The tags it was asked to clear. */
  asked: string[]
  /** The registration's notifications before it changed any: tag, when each came (epoch ms) and when the
   *  daemon sent it (`sentAt`, daemon epoch seconds; null when it did not say). */
  present: { tag: string; at: number | null; sentAt: number | null }[]
  /** The tags it showed the quiet notice under, replacing what the shade had under each. */
  replaced: string[]
  /** The tags it closed. */
  closed: string[]
  /** The tags left showing the quiet notice, so one stays on screen (`keepOne`). */
  held: string[]
}

/** When a notification came: the time the worker put in its data (Safari has no `timestamp`), else its own. */
export const shownAt = (n: Pick<ShownNotification, 'timestamp' | 'data'>): number | null => {
  const at = (n.data as { at?: unknown } | null | undefined)?.at
  return typeof at === 'number' ? at : typeof n.timestamp === 'number' ? n.timestamp : null
}

/** When the daemon sent a shown notification (daemon epoch seconds), as the worker put it in its data. */
export const sentAtOf = (n: Pick<ShownNotification, 'data'>): number | null => {
  const at = (n.data as { sentAt?: unknown } | null | undefined)?.sentAt
  return typeof at === 'number' ? at : null
}

/** A notice the worker left in place of cleared ones (`clearTags`): says only that they were cleared. */
export const isQuiet = (n: Pick<ShownNotification, 'data'>) => (n.data as { quiet?: unknown } | null | undefined)?.quiet === true

/** The quiet notice's words: true whatever else the device shows. */
export function quietText(daemonName?: string | null): { title: string; body: string } {
  const where = daemonName ? ` on ${daemonName}` : ''
  return { title: 'Notifications cleared', body: `What you saw or answered${where} was taken off this screen.` }
}

export interface ClearOptions {
  /** A push that shows nothing must leave one notification of this registration (Chrome counts its rows;
   *  with none it shows its own "updated in the background"). */
  keepOne?: boolean
  /** The daemon's time of the push (epoch s): a notification it sent later is newer news, never cleared. */
  sentAt?: number
  /** What this device last did under each tag (`lib/shown-tags.ts`): a tag the registration no longer lists
   *  is not shown again just to close it when it was closed since, or shown after this clear was sent. */
  known?: ReadonlyMap<string, { at: number; shown: boolean }>
  /** The quiet notice shown under each tag before it is closed, and left where one has to stay. */
  notice: { title: string; body: string; url: string; icon?: string; badge?: string }
  now?: number
}

/**
 * Takes away the notifications under these tags, by showing a quiet notice under each tag and closing that.
 * On Android a notification with a tag is the shade's entry for that origin and tag, so showing one under
 * the same tag replaces what is there, even one `getNotifications()` does not list (its row was dropped,
 * after 7 days or a re-registration); and after a browser restart `close()` on a listed one does nothing
 * until it has been shown again. Closing what was just shown always works.
 *
 * `keepOne`: when nothing else of this registration would stay, one replacement stays (the first asked,
 * the daemon's newest), saying they were cleared; a quiet notice from before counts as staying. A notice
 * from before is closed once anything else stays.
 */
export async function clearTags(
  registration: NotificationRegistration,
  asked: readonly string[],
  options: ClearOptions,
): Promise<CloseOutcome> {
  const { keepOne = false, sentAt, known, notice, now = Date.now() } = options
  const shown = await registration.getNotifications()
  const present = shown.map((n) => ({ tag: n.tag, at: shownAt(n), sentAt: sentAtOf(n) }))
  const byTag = new Map(shown.map((n) => [n.tag, n]))
  const newer = (n: ShownNotification) => {
    const shownSentAt = sentAtOf(n)
    // Compare times from the same daemon. Either side may predate the timestamp field.
    return typeof sentAt === 'number' && typeof shownSentAt === 'number' && shownSentAt >= sentAt
  }
  const targets = [
    ...new Set(
      asked.filter((tag) => {
        const n = byTag.get(tag)
        if (n) return !newer(n)
        const last = known?.get(tag)
        if (!last) return true // nothing known of it: maybe on screen from before
        return last.shown && !(typeof sentAt === 'number' && last.at > sentAt * 1000)
      }),
    ),
  ]
  const clearing = new Set(targets)
  const staying = shown.filter((n) => !clearing.has(n.tag) && !isQuiet(n))
  const oldNotices = shown.filter((n) => !clearing.has(n.tag) && isQuiet(n))
  const outcome: CloseOutcome = { asked: [...asked], present, replaced: [], closed: [], held: [] }
  // What must stay so that one does: nothing when a real one stays (or this is not a bare clear).
  const mustKeep = keepOne && !staying.length
  const keepNotice = mustKeep ? oldNotices[0] : undefined
  // Nothing to clear here, nothing else listed: the notice all the same, under the first asked (else this push
  // would leave none, and Chrome shows its own).
  const keepTag = mustKeep && !keepNotice ? (targets[0] ?? asked[0]) : undefined
  // A notice from before goes too, the same way (after a restart only a notification shown again closes).
  const all = [...targets, ...oldNotices.filter((n) => n !== keepNotice).map((n) => n.tag)]
  if (keepTag !== undefined && !clearing.has(keepTag)) all.unshift(keepTag)
  for (const tag of all) {
    try {
      await registration.showNotification(notice.title, {
        body: notice.body,
        tag,
        silent: true,
        renotify: false,
        requireInteraction: false,
        timestamp: now,
        data: { url: notice.url, at: now, sentAt, quiet: true },
        ...(notice.icon ? { icon: notice.icon } : {}),
        ...(notice.badge ? { badge: notice.badge } : {}),
      } as NotificationOptions)
      outcome.replaced.push(tag)
    } catch {
      // Shown under it or not, what the registration lists is closed below all the same.
    }
  }
  for (const tag of all) {
    if (tag === keepTag) {
      outcome.held.push(tag) // the notice if it was shown, else what was there, rather than nothing
      continue
    }
    const own = (await registration.getNotifications({ tag })).filter((n) => n.tag === tag)
    for (const n of own) n.close()
    if (own.length || outcome.replaced.includes(tag)) outcome.closed.push(tag)
  }
  return outcome
}

/** Whether a notification stays pinned on screen (`requireInteraction: true`): only kinds that genuinely
 *  block or wait for an owner action (approvals, questions, plans, errors, trigger approvals, due Todo items,
 *  expired login, restart recovery). Informational and finished-turn notices auto-dismiss. */
export const staysOnScreen = (kind: string | undefined) =>
  kind === 'attention' || kind === 'trigger_approval' || kind === 'inbox' || kind === 'login' || kind === 'recovery'

/** Best-effort auto-close dwell duration in milliseconds for non-blocking notifications; null for blocking
 *  notifications that remain until handled or dismissed. */
export function autoCloseMs(kind: string | undefined): number | null {
  if (kind === 'done') return 8_000
  if (
    kind === 'plan_usage' ||
    kind === 'trigger' ||
    kind === 'fresh_start' ||
    kind === 'ended' ||
    kind === 'undelivered' ||
    kind === 'team_trust'
  )
    return 10_000
  return null
}

/** Whether a notification that replaces one of the same tag alerts again: only for actionable prompts that
 *  need the owner (finished turns and informational updates replace quietly). */
export const alertsAgain = (kind: string | undefined) =>
  kind === 'attention' || kind === 'trigger_approval' || kind === 'inbox'
