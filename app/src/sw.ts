/// <reference lib="webworker" />
// One script, several registrations: the root one caches the app shell; one per daemon (scope
// <base>push/<daemonId>/) holds that daemon's push subscription, since each daemon has its own VAPID key
// and a registration can only hold one subscription.
import { clientsClaim } from 'workbox-core'
import { cleanupOutdatedCaches, createHandlerBoundToURL, precacheAndRoute } from 'workbox-precaching'
import { NavigationRoute, registerRoute } from 'workbox-routing'
import { NOT_THE_APP, RELOAD_HEADER } from './lib/sw-routes'
import {
  alertsAgain,
  autoCloseMs,
  clearTags,
  pushTag,
  pushUrl,
  quietText,
  sentAtOf,
  sessionTag,
  staysOnScreen,
  type CloseOutcome,
  type PushKind,
} from './lib/sw-notifications'
import { noteTags, readTags } from './lib/shown-tags'
import { logPush, pushRecord, type PushLogEvent } from './lib/push-log'
import { appBaseOf, openFromNotification } from './lib/push-click'
import { savePushClick } from './lib/push-click-store'

declare const self: ServiceWorkerGlobalScope

// A new version takes over at once, and the open app reloads into it (`reloadOnUpdate`). Without this
// it waits until every tab of the app is closed, which on a phone can be never.
void self.skipWaiting()
clientsClaim()
// Refresh even immutable files at their real HTTP cache keys, before the precache route can answer.
registerRoute(
  ({ request, sameOrigin }) => sameOrigin && request.headers.has(RELOAD_HEADER),
  ({ request }) => fetch(request),
)
precacheAndRoute(self.__WB_MANIFEST)
cleanupOutdatedCaches()
// A reload of any page (`/d/…/s/…`) is the cached app, not the network: with the daemon's machine down,
// the page would be its proxy's error page (`lib/sw-routes.ts`).
registerRoute(new NavigationRoute(createHandlerBoundToURL(new URL('index.html', self.location.href).href), { denylist: NOT_THE_APP }))

interface PushPayload {
  client_ref: string
  daemon_name?: string
  session_id?: string | null // none for news of the daemon itself (its Claude login expired)
  session_name?: string | null
  kind?: PushKind // plan_usage: a Claude or Codex plan is limited
  trigger?: string | null // the trigger a `trigger` (or `trigger_approval`) push is about
  inbox_item?: number | null // Todo item an `inbox` push is about (due, handed, or due and not handed)
  plan_account?: string | null // the account a `plan_usage` push is about (`<provider>:<key>`)
  title: string
  body: string
  sent_at?: number // daemon epoch seconds, shared by notifications and clears
  settled?: string[] // notifications to take away, by their tag after `client_ref`: sessions seen or answered
  // since, and the daemon's notices settled since (`login`, `plan_usage`,
  // `plan_usage:<provider>:<key>`, `recovery`, `inbox:<id>`, `trigger:<name>`, `trigger_approval:<name>`)
}

/** The app's base path, as this registration's scope gives it. */
const appBase = () => new URL(appBaseOf(self.registration.scope)).pathname

const VERSION: string = import.meta.env.VITE_APP_VERSION ?? ''

/** Keeps what was done (tags and times only, `lib/push-log.ts`) and tells an open app, which posts it to the
 *  daemon. Never fails the event. */
async function log(
  event: PushLogEvent,
  fields: { kind?: string | null; ref?: string | null; session?: string | null; tag?: string | null; sentAt?: number | null },
  outcome?: CloseOutcome,
  keepOne = false,
) {
  await logPush(pushRecord(event, { ...fields, scope: self.registration.scope, version: VERSION }, outcome, keepOne))
  try {
    for (const client of await self.clients.matchAll({ type: 'window' })) client.postMessage({ type: 'push-log' })
  } catch {
    // the app posts it at its next start all the same
  }
}

/** Takes away the notifications a push names (`settled`), by showing a quiet notice under each tag and closing
 *  it (`clearTags`), and keeps note of what it showed and closed (`lib/shown-tags.ts`). */
async function clearSettled(data: PushPayload, keepOne: boolean): Promise<CloseOutcome> {
  const scope = self.registration.scope
  const asked = (data.settled ?? []).map((key) => sessionTag(data.client_ref, key))
  const known = await readTags(scope)
  const outcome = await clearTags(self.registration, asked, {
    keepOne,
    sentAt: data.sent_at,
    known,
    notice: { ...quietText(data.daemon_name), url: appBase(), icon: `${appBase()}icon-192.png`, badge: `${appBase()}badge-96.png` },
  })
  await noteTags(scope, outcome.closed, false)
  await noteTags(scope, outcome.held, true)
  return outcome
}

self.addEventListener('push', (event) => {
  const data = event.data?.json() as PushPayload | undefined
  if (!data) return
  // Only notifications that no longer matter (read, answered or gone elsewhere): what is left on screen
  // must be one of this registration's, so where nothing else stays one of them stays as a quiet notice.
  if (data.kind === 'clear')
    return event.waitUntil(
      clearSettled(data, true).then((outcome) =>
        log('clear', { kind: data.kind, ref: data.client_ref, sentAt: data.sent_at }, outcome, true),
      ),
    )
  const tag = pushTag(data.client_ref, data)
  const url = pushUrl(appBase(), data.client_ref, data)
  const shownTime = Date.now()
  const dwellMs = autoCloseMs(data.kind)
  event.waitUntil(
    // One notification per session: a newer one replaces it (a finished turn replaces a handled
    // approval), alerting again only when the owner is needed. Blocking prompts stay on screen until
    // dismissed or settled; transient finished/informational notices auto-dismiss after their dwell time.
    self.registration
      .showNotification(data.title, {
        body: data.body,
        tag,
        renotify: alertsAgain(data.kind),
        requireInteraction: staysOnScreen(data.kind),
        timestamp: shownTime,
        data: { url, at: shownTime, sentAt: data.sent_at, kind: data.kind }, // when it came (Safari has no `timestamp`)
        icon: `${appBase()}icon-192.png`, // Android draws no SVG here
        badge: `${appBase()}badge-96.png`, // the status bar's monochrome mark; without it, the browser's
      } as NotificationOptions)
      .then(() => noteTags(self.registration.scope, [tag], true))
      .then(() => clearSettled(data, false))
      .then((outcome) =>
        log(
          'show',
          { kind: data.kind ?? null, ref: data.client_ref, session: data.session_id ?? null, tag, sentAt: data.sent_at },
          outcome,
        ),
      )
      .then(() => {
        if (dwellMs === null) return
        // Best-effort auto-close for transient banners so they do not linger; skip if replaced by a newer push.
        setTimeout(() => {
          void self.registration.getNotifications({ tag }).then((shown) => {
            const matching = shown.filter((n) => {
              const s = sentAtOf(n)
              return data.sent_at === undefined || s === null || s <= data.sent_at
            })
            for (const n of matching) n.close()
            if (matching.length) void noteTags(self.registration.scope, [tag], false)
          })
        }, dwellMs)
      }),
  )
})

// Swiped away (or closed by the system): the daemon still counts it as shown until its session settles.
self.addEventListener('notificationclose', (event) => {
  event.waitUntil(
    Promise.all([noteTags(self.registration.scope, [event.notification.tag], false), log('dismiss', { tag: event.notification.tag })]),
  )
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const url = (event.notification.data as { url: string }).url
  // At once, no network: the app's best window is told where to go and, once it says it went, brought
  // forward; else it is navigated (if this worker controls it) or a new window opens (`lib/push-click.ts`).
  // What happened is kept for the app to post (`push-click` diagnostics).
  event.waitUntil(
    (async () => {
      const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
      const record = await openFromNotification(url, all, appBaseOf(self.registration.scope), {
        openWindow: (to) => self.clients.openWindow(to),
      })
      console.info('[push-click]', JSON.stringify(record))
      await Promise.all([
        savePushClick(record),
        noteTags(self.registration.scope, [event.notification.tag], false),
        log('tap', { tag: event.notification.tag }),
      ])
    })(),
  )
})
