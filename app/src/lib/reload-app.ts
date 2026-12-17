import { RELOAD_HEADER } from './sw-routes'
import { appBaseOf } from './push-click'

// Ordinary fetches miss NavigationRoute. Workbox strips analytics parameters from precache
// lookups, but keeps this one. no-store alone would only bypass the browser's HTTP cache.
async function probe(url: URL, signal: AbortSignal) {
  url.searchParams.set('muxtower-reload', Date.now().toString())
  const response = await fetch(url, { cache: 'no-store', mode: 'same-origin', signal })
  if (!response.ok) throw new Error('App unavailable')
  return response
}

async function checkApp(base: URL) {
  const signal = AbortSignal.timeout(45_000) // the whole download, on a slow phone connection too
  const index = await probe(new URL(base), signal)
  const doc = new DOMParser().parseFromString(await index.text(), 'text/html')
  const src = doc.querySelector('script[type="module"][src]')?.getAttribute('src')
  // The demo build is titled "muxtower demo".
  if (!doc.title.startsWith('muxtower') || !doc.getElementById('root') || !src) throw new Error('Unexpected page')
  // A navigation reload alone can reuse immutable JS and CSS. Refresh the shell's real
  // URLs in the HTTP cache too. sw.ts routes these straight to the network before Workbox.
  const files = new Set([src])
  for (const link of doc.querySelectorAll('link[rel="modulepreload"],link[rel="stylesheet"]')) {
    const href = link.getAttribute('href')
    if (href) files.add(href)
  }
  await Promise.all(
    Array.from(files, async (file) => {
      const url = new URL(file, base)
      if (!url.href.startsWith(base.href)) throw new Error('Unexpected asset')
      const response = await fetch(url, { cache: 'reload', mode: 'same-origin', headers: { [RELOAD_HEADER]: '1' }, signal })
      const expected = url.pathname.endsWith('.css') ? /text\/css/i : /javascript|ecmascript/i
      if (!response.ok || !expected.test(response.headers.get('content-type') ?? '') || !(await response.text()).trim())
        throw new Error('Asset unavailable')
    }),
  )
}

async function clearApp(base: URL) {
  const registrations = (await navigator.serviceWorker?.getRegistrations()) ?? []
  const scopes = [base.href]
  for (const registration of registrations) {
    if (registration.scope === base.href) await registration.unregister()
    else if (registration.scope.startsWith(base.href + 'push/') && appBaseOf(registration.scope) === base.href) {
      scopes.push(registration.scope)
      void registration.update().catch(() => undefined)
    }
  }
  // sw.ts runs the same Workbox precache in every scope. Delete only its exact default
  // names, leaving the wake-word pack and other apps on this origin alone.
  if (typeof caches !== 'undefined') {
    await Promise.all(
      scopes.flatMap((scope) => ['workbox-precache-v2', 'workbox-runtime'].map((name) => caches.delete(`${name}-${scope}`))),
    )
  }
}

/** Throws, with nothing cleared, when the app can't be fetched. Past that check it always reloads: a step of the
 *  clearing that fails (blocked storage, say) must not leave the page open without its worker. */
export async function reloadApp(reload = () => location.reload()) {
  const base = new URL(import.meta.env.BASE_URL, location.origin)
  await checkApp(base)
  await clearApp(base).catch(() => undefined)
  reload()
}
