import { afterEach, expect, it, vi } from 'vitest'
import { reloadApp } from './reload-app'

const html = '<title>muxtower</title><div id="root"></div><script type="module" src="/assets/main.js"></script>'
const base = location.origin + '/'
const registration = (path: string) => ({ scope: base + path, unregister: vi.fn(), update: vi.fn().mockRejectedValue(new Error()) })

function setup() {
  const page = registration('')
  const push = [registration('push/one/'), registration('push/two/')]
  const other = registration('other/')
  vi.stubGlobal('navigator', { serviceWorker: { getRegistrations: async () => [page, ...push, other] } })
  const remove = vi.fn()
  vi.stubGlobal('caches', { delete: remove })
  const request = vi
    .fn()
    .mockResolvedValueOnce(new Response(html))
    .mockResolvedValueOnce(new Response('export {}', { headers: { 'content-type': 'text/javascript' } }))
  vi.stubGlobal('fetch', request)
  return { page, push, other, remove, request, reload: vi.fn() }
}

afterEach(() => vi.unstubAllGlobals())

it('checks fresh files, keeps pairing and push subscriptions, and deletes only scoped Workbox caches', async () => {
  const { page, push, other, remove, request, reload } = setup()
  const storage = new Proxy(
    {},
    {
      get: () => {
        throw new Error('Unexpected storage access')
      },
    },
  )
  vi.stubGlobal('localStorage', storage)
  vi.stubGlobal('indexedDB', storage)
  await reloadApp(reload)
  expect(request).toHaveBeenCalledTimes(2)
  const [index, script] = request.mock.calls
  expect(index[0].searchParams.has('muxtower-reload')).toBe(true)
  expect(index[1].cache).toBe('no-store')
  expect(script[0].href).toBe(base + 'assets/main.js')
  expect(script[1]).toMatchObject({ cache: 'reload', headers: { 'X-Muxtower-Reload': '1' } })
  expect(page.unregister).toHaveBeenCalledOnce()
  for (const reg of push) {
    expect(reg.unregister).not.toHaveBeenCalled()
    expect(reg.update).toHaveBeenCalledOnce()
  }
  expect(other.unregister).not.toHaveBeenCalled()
  expect(other.update).not.toHaveBeenCalled()
  expect(remove.mock.calls.flat()).toEqual(
    [page, ...push].flatMap(({ scope }) => ['workbox-precache-v2-' + scope, 'workbox-runtime-' + scope]),
  )
  expect(remove).not.toHaveBeenCalledWith('muxtower-kws-v1')
  expect(reload).toHaveBeenCalledOnce()
})

it.each(['offline', 'login', 'bad script'])('clears nothing when the probe fails: %s', async (failure) => {
  const { page, push, remove, request, reload } = setup()
  request.mockReset()
  if (failure === 'offline') request.mockRejectedValue(new Error())
  else {
    if (failure === 'bad script') request.mockResolvedValueOnce(new Response(html))
    request.mockResolvedValue(new Response('<title>Sign in</title>'))
  }
  await expect(reloadApp(reload)).rejects.toThrow()
  expect(page.unregister).not.toHaveBeenCalled()
  expect(push[0].update).not.toHaveBeenCalled()
  expect(remove).not.toHaveBeenCalled()
  expect(reload).not.toHaveBeenCalled()
})

it('reloads on plain HTTP without worker or cache APIs', async () => {
  const { reload } = setup()
  vi.stubGlobal('navigator', {})
  vi.stubGlobal('caches', undefined)
  await reloadApp(reload)
  expect(reload).toHaveBeenCalledOnce()
})

it('still reloads when clearing fails after the check passed', async () => {
  const { page, remove, reload } = setup()
  remove.mockRejectedValue(new Error('blocked'))
  await reloadApp(reload)
  expect(page.unregister).toHaveBeenCalledOnce()
  expect(reload).toHaveBeenCalledOnce()
})

it('accepts the demo build, whose page has a longer title', async () => {
  const { request, reload } = setup()
  request.mockReset()
  request
    .mockResolvedValueOnce(new Response(html.replace('<title>muxtower<', '<title>muxtower demo<')))
    .mockResolvedValueOnce(new Response('export {}', { headers: { 'content-type': 'text/javascript' } }))
  await reloadApp(reload)
  expect(reload).toHaveBeenCalledOnce()
})
