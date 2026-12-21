import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { SettingView, VendorMarks } from '@/lib/api/types'
import { useVendorMarks } from '@/lib/daemons/use-vendor-marks'
import { daemonKey } from '@/lib/query'
import { useDaemonsStore } from '@/lib/daemons/store'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { FirstVisitPrompt, LOGOS_TIP, useVisit, wantsLogos } from './first-visit-prompt'

const push = vi.hoisted(() => ({ support: 'ok', subscribed: false, subscribe: vi.fn(async () => undefined) }))
vi.mock('@/features/push/api/use-push', () => ({
  pushSupport: () => push.support,
  anySubscribed: async () => push.subscribed,
  subscribe: push.subscribe,
}))

const OFFER = {
  key: 'concierge.enabled', label: 'Concierge', kind: 'bool', value: false, offer: true, section: 'Concierge', choices: [],
  help: 'One assistant you talk to instead of each session.', applies: 'now', default: false, source: 'app', pending: false,
} as unknown as SettingView // prettier-ignore

let patched: unknown[]
function hub(offer: boolean) {
  patched = []
  server.use(
    http.get(`${DAEMON_URL}/v1/settings`, () => HttpResponse.json({ machine: 'hub', settings: [{ ...OFFER, offer }] })),
    http.patch(`${DAEMON_URL}/v1/settings`, async ({ request }) => {
      patched.push(((await request.json()) as { values: unknown }).values)
      return HttpResponse.json({ machine: 'hub', settings: [{ ...OFFER, offer: false }] })
    }),
  )
  return addDaemon()
}

/** A new visit: the app started again (the visit's choice is in memory only). */
const visit = () => {
  useVisit.setState({ slot: undefined, done: false })
  return render(<FirstVisitPrompt />, { wrapper: wrapper() })
}

beforeEach(() => {
  push.support = 'ok'
  push.subscribed = false
  push.subscribe.mockClear()
  useDaemonsStore.setState({ pushPrompted: false })
})

it('push first, alone; either answer asks no more; the offer comes on the next visit, and Not now sends false', async () => {
  const daemon = hub(true)
  const first = visit()
  expect(await screen.findByText('Get notified on this device')).toBeInTheDocument()
  expect(screen.queryByText('Concierge:')).toBeNull() // never two at once
  fireEvent.click(screen.getByRole('button', { name: 'Turn on' }))
  await waitFor(() => expect(push.subscribe).toHaveBeenCalledWith(expect.anything(), daemon.id))
  await waitFor(() => expect(screen.queryByText('Get notified on this device')).toBeNull())
  expect(useDaemonsStore.getState().pushPrompted).toBe(true)
  first.unmount()

  visit() // the next visit: the offer, as "label: help", the help's first letter lowered
  expect(await screen.findByText('Concierge:')).toBeInTheDocument()
  expect(screen.getByText(/one assistant you talk to instead of each session\./)).toBeInTheDocument()
  expect(screen.queryByText('Get notified on this device')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
  await waitFor(() => expect(patched).toEqual([{ 'concierge.enabled': false }]))
  await waitFor(() => expect(screen.queryByText('Concierge:')).toBeNull())
})

it('no push prompt where push cannot work or is on already: the offer on this visit', async () => {
  hub(true)
  push.support = 'unsupported'
  const one = visit()
  expect(await screen.findByText('Concierge:')).toBeInTheDocument()
  one.unmount()
  push.support = 'ok'
  push.subscribed = true
  visit()
  expect(await screen.findByText('Concierge:')).toBeInTheDocument()
  expect(useDaemonsStore.getState().pushPrompted).toBe(false)
})

it('Not now to push: nothing more this visit; nothing offered: nothing shown', async () => {
  hub(false)
  visit()
  fireEvent.click(await screen.findByRole('button', { name: 'Not now' }))
  expect(useDaemonsStore.getState().pushPrompted).toBe(true)
  expect(push.subscribe).not.toHaveBeenCalled()
  await waitFor(() => expect(screen.queryByRole('status')).toBeNull())
  const { container } = visit()
  await act(async () => {})
  await waitFor(() => expect(useVisit.getState().slot).toEqual({ kind: 'none' }))
  expect(container).toBeEmptyDOMElement()
})

describe('vendor logos', () => {
  const NONE: VendorMarks = { enabled: true, logos: {}, unavailable: [], error: null }
  const SOME: VendorMarks = { ...NONE, logos: { codex: { shape: 'demo-hexagon', icon: 'logo-codex', presentation: 'mask' } } }
  const PROMPT = 'Vendor logos are on, but none are downloaded yet.'
  let puts: unknown[]
  let gate: Promise<void> = Promise.resolve()
  /** A hub offering nothing else, its logos as `marks`; a download answers `after` (a status alone: it fails). */
  function logosHub(marks: VendorMarks, after: VendorMarks | number = SOME) {
    puts = []
    push.support = 'unsupported'
    hub(false)
    let now = marks
    server.use(
      http.get(`${DAEMON_URL}/v1/runtimes/marks`, () => HttpResponse.json(now)),
      http.put(`${DAEMON_URL}/v1/runtimes/marks`, async ({ request }) => {
        puts.push(await request.json())
        await gate
        if (typeof after === 'number') return HttpResponse.json({ detail: 'boom' }, { status: after })
        now = after
        return HttpResponse.json(after)
      }),
    )
    return { set: (next: VendorMarks) => (now = next) }
  }
  let client: QueryClient
  /** A new visit; `same`: in the same page (its query cache kept), as the list mounts the prompt again. */
  const show = (same = false) => {
    useVisit.setState({ slot: undefined, done: false })
    if (!same) client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    return render(
      <QueryClientProvider client={client}>
        <FirstVisitPrompt />
      </QueryClientProvider>,
    )
  }
  const settled = async () => {
    await waitFor(() => expect(useVisit.getState().slot).toBeDefined())
    await act(async () => {})
  }

  beforeEach(() => localStorage.removeItem(`muxtower.tip.${LOGOS_TIP}`))

  it('wants a prompt only when on and none is downloaded', () => {
    expect(wantsLogos(NONE)).toBe(true)
    expect(wantsLogos(SOME)).toBe(false)
    expect(wantsLogos({ ...NONE, enabled: false })).toBe(false)
    expect(wantsLogos(undefined)).toBe(false) // not known yet, or a hub too old to say
  })

  it('on (explicitly or by default: the hub says enabled either way) with none downloaded: the prompt', async () => {
    logosHub(NONE)
    show()
    expect(await screen.findByText(PROMPT)).toBeInTheDocument()
    expect(screen.getByRole('status', { name: 'Vendor logos' })).toBeInTheDocument()
  })

  it('off, or some downloaded, or a hub that cannot say: nothing', async () => {
    for (const marks of [{ ...NONE, enabled: false }, SOME]) {
      logosHub(marks)
      const one = show()
      await settled()
      expect(useVisit.getState().slot).toEqual({ kind: 'none' })
      expect(one.container).toBeEmptyDOMElement()
      one.unmount()
    }
    logosHub(NONE)
    server.use(http.get(`${DAEMON_URL}/v1/runtimes/marks`, () => HttpResponse.json({ detail: 'Not Found' }, { status: 404 })))
    const old = show()
    await settled()
    expect(old.container).toBeEmptyDOMElement()
  })

  it('an old hub that refused is not asked again on remount, by the prompt or by an agent mark (one query definition)', async () => {
    logosHub(NONE)
    let gets = 0
    server.use(
      http.get(`${DAEMON_URL}/v1/runtimes/marks`, () => {
        gets++
        return HttpResponse.json({ detail: 'Not Found' }, { status: 404 })
      }),
    )
    const one = show()
    await settled()
    expect(gets).toBe(1)
    one.unmount()
    const again = show(true)
    await settled()
    again.unmount()
    const id = useDaemonsStore.getState().daemons[0]!.id
    function Mark() {
      return <span>{useVendorMarks(id).isError ? 'refused' : 'asking'}</span>
    }
    render(
      <QueryClientProvider client={client}>
        <Mark />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('refused')).toBeInTheDocument()
    await act(async () => {})
    expect(gets).toBe(1)
  })

  it('Dismiss: gone, kept on this device, never asked again', async () => {
    logosHub(NONE)
    const one = show()
    fireEvent.click(await screen.findByRole('button', { name: 'Dismiss' }))
    await waitFor(() => expect(screen.queryByText(PROMPT)).toBeNull())
    expect(localStorage.getItem(`muxtower.tip.${LOGOS_TIP}`)).toBe('1')
    expect(puts).toEqual([])
    one.unmount()
    const next = show()
    await settled()
    expect(next.container).toBeEmptyDOMElement()
  })

  it('Download runs the hub fetch (PUT enabled), says so meanwhile, and goes for good once a logo came', async () => {
    const marks = logosHub(NONE)
    let release!: () => void
    gate = new Promise((r) => (release = r))
    const one = show()
    fireEvent.click(await screen.findByRole('button', { name: 'Download' }))
    expect(await screen.findByText('Downloading logos…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Dismiss' })).toBeDisabled()
    release()
    gate = Promise.resolve()
    await waitFor(() => expect(screen.queryByRole('status', { name: 'Vendor logos' })).toBeNull())
    expect(puts).toEqual([{ enabled: true }])
    expect(localStorage.getItem(`muxtower.tip.${LOGOS_TIP}`)).toBe('1')
    one.unmount()
    marks.set(NONE) // logos removed later (switched off and on): still not asked again here
    const next = show()
    await settled()
    expect(next.container).toBeEmptyDOMElement()
  })

  it('a download that fails says why and stays, with Try again; the hub’s own error is shown as Settings shows it', async () => {
    logosHub(NONE, 500)
    const one = show()
    fireEvent.click(await screen.findByRole('button', { name: 'Download' }))
    expect(await screen.findByText('Could not download the logos.')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toBeInTheDocument()
    expect(localStorage.getItem(`muxtower.tip.${LOGOS_TIP}`)).toBeNull()
    one.unmount()

    logosHub(NONE, { ...NONE, error: 'Could not reach the logo source.' })
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Download' }))
    expect(await screen.findByText('Could not reach the logo source.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(puts).toEqual([{ enabled: true }, { enabled: true }]))
    expect(localStorage.getItem(`muxtower.tip.${LOGOS_TIP}`)).toBeNull()
  })

  it('switched off while shown: hidden; on again this visit: back', async () => {
    logosHub(NONE)
    show()
    expect(await screen.findByText(PROMPT)).toBeInTheDocument()
    const key = daemonKey(useDaemonsStore.getState().daemons[0]!.id, 'vendor-marks')
    act(() => client.setQueryData(key, { ...NONE, enabled: false }))
    await waitFor(() => expect(screen.queryByText(PROMPT)).toBeNull())
    act(() => client.setQueryData(key, NONE))
    expect(await screen.findByText(PROMPT)).toBeInTheDocument()
  })

  it('push comes first; the logos wait for the next visit', async () => {
    logosHub(NONE)
    push.support = 'ok'
    const one = show()
    expect(await screen.findByText('Get notified on this device')).toBeInTheDocument()
    expect(screen.queryByText(PROMPT)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
    one.unmount()
    show()
    expect(await screen.findByText(PROMPT)).toBeInTheDocument()
  })
})
