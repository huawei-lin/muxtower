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
  const signal = AbortSignal.timeout(15000)
  const index = await probe(new URL(base), signal)
  const doc = new DOMParser().parseFromString(await index.text(), 'text/html')
  const src = doc.querySelector('script[type="module"][src]')?.getAttribute('src')
  if (doc.title !== 'muxtower' || !doc.getElementById('root') || !src) throw new Error('Unexpected page')
  const entry = new URL(src, base)
  if (!entry.href.startsWith(base.href)) throw new Error('Unexpected script')
  const script = await probe(entry, signal)
  if (!/javascript|ecmascript/i.test(script.headers.get('content-type') ?? '') || !(await script.text()).trim())
    throw new Error('Script unavailable')
}

export async function reloadApp(reload = () => location.reload()) {
  const base = new URL(import.meta.env.BASE_URL, location.origin)
  await checkApp(base)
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
  reload()
}
