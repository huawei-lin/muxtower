import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import type { SessionUsage } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { askBlocked, UsageBody } from './usage-dialog'

const NOW = Date.parse('2026-12-11T10:00:00Z')
const session = wholeSession({ id: 's1', name: 'photo-album TL', cwd: '/home/dev/photo-album', project: 'acme/photo-album' })
const day = (d: string, k = 1) => ({
  day: d,
  input: 40_000 * k,
  cache_read: 2_000_000 * k,
  cache_write: 150_000 * k,
  output: 20_000 * k,
  responses: 30,
  rewrites: 0,
})
const usage: SessionUsage = {
  session_id: 's1',
  context: {
    tokens: 344_000,
    threshold: 400_000,
    threshold_source: 'model_default',
    window: 1_000_000,
    model: 'claude-test-1',
    read_at: '2026-12-11T09:59:00Z',
    stale: false,
    share: 0.86,
    over: false,
  },
  headroom: 56_000,
  model: 'claude-test-1',
  days: ['2026-12-05', '2026-12-06', '2026-12-07', '2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11'].map((d, i) => day(d, i + 1)),
  zone: 'UTC',
  lifetime: {
    input: 1,
    cache_read: 47_000_000,
    cache_write: 100_000,
    output: 0,
    responses: 900,
    cost_usd: 51.2,
    unpriced: 0,
    recorded: 0,
    unestimated: 0,
    since: '2026-12-01T08:00:00Z',
  },
  thread: {
    input: 1,
    cache_read: 1_000_000,
    cache_write: 0,
    output: 0,
    responses: 9,
    cost_usd: null,
    unpriced: 9,
    recorded: 0,
    unestimated: 0,
    since: '2026-12-11T08:00:00Z',
  },
  rewrites: {
    count: 2,
    tokens: 592_000,
    last_at: '2026-12-11T08:42:00Z',
    recent: [
      { at: '2026-12-11T08:42:00Z', model: 'claude-test-1', input: 12, cache_read: 30_000, cache_write: 312_000, output: 800, share: 0.91 },
    ],
    rule: { min_tokens: 50_000, min_share: 0.5, provisional: true },
  },
  coverage: { source: 'Claude Code logs (claude-transcript)', logs: 2, missing: 1, subagents_counted: false },
  plan_note: 'Plan usage is per account: it cannot be split per session.',
}

const zones: string[] = []
function answer(status = 200, body: SessionUsage = usage) {
  zones.length = 0
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/s1/usage`, ({ request }) => {
      zones.push(new URL(request.url).searchParams.get('tz') ?? '')
      return status === 200 ? HttpResponse.json(body) : HttpResponse.json({ detail: 'nope' }, { status })
    }),
  )
}
function targets(default_role: string | null, holders = 1) {
  server.use(
    http.get(`${DAEMON_URL}/v1/projects/:project/handoff-targets`, () =>
      HttpResponse.json({
        project: 'acme/photo-album',
        default_role,
        roles: default_role ? [{ role: default_role, sessions: holders }] : [],
        sessions: [],
      }),
    ),
  )
}
function show(shown = session) {
  const Wrapper = wrapper()
  const daemon = addDaemon()
  render(
    <Wrapper>
      <UsageBody daemonId={daemon.id} session={shown} now={NOW} />
    </Wrapper>,
  )
}

beforeEach(() => targets('PM'))

describe('UsageBody', () => {
  it('shows the context, the week, the rewrites, the totals and where they come from, its days in this device’s zone', async () => {
    answer()
    show()
    const current = await screen.findByRole('region', { name: 'Current context' })
    expect(zones).toEqual([Intl.DateTimeFormat().resolvedOptions().timeZone])
    expect(current).toHaveTextContent('read 1 min ago')
    expect(current).toHaveTextContent('344k/ 400k auto-compact')
    expect(within(current).getByRole('meter', { name: 'Context 86% of 400k' })).toHaveAttribute('aria-valuenow', '86')
    expect(current).toHaveTextContent('About 56k tokens left before it compacts on its own.')
    expect(current).toHaveTextContent('approximate')
    const week = screen.getByRole('region', { name: 'Last 7 days' })
    expect(within(week).getByRole('img', { name: /Tokens per day over the last 7 days/ })).toBeInTheDocument()
    expect(week).toHaveTextContent('Today')
    expect(within(week).getByText('Cache read').nextSibling).toHaveTextContent('56M')
    const rewrites = screen.getByRole('region', { name: 'Large cache rewrites' })
    expect(rewrites).toHaveTextContent('2 in 7 days')
    expect(rewrites).toHaveTextContent('Last Today 08:42 · 592k written in all')
    expect(rewrites).toHaveTextContent('Wrote 312k, 91% of that request’s input')
    expect(rewrites).toHaveTextContent('Input 12 · cache read 30k · cache write 312k · output 800')
    expect(rewrites).toHaveTextContent('A provisional rule')
    expect(rewrites).toHaveTextContent('does not tell which')
    const totals = screen.getByRole('region', { name: 'Totals' })
    expect(totals).toHaveTextContent('API price ≈ $51 (estimate)')
    expect(totals).toHaveTextContent('API price no price data') // the thread: no price behind it, never $0
    expect(totals).toHaveTextContent('cannot be split per session')
    expect(screen.getByText(/Subagents are not counted/)).toHaveTextContent('2 logs read, 1 missing')
  })

  it('shows the cost the agent recorded as its own, beside the estimate of the rest', async () => {
    answer(200, {
      ...usage,
      recorded_by: 'OpenCode',
      lifetime: { ...usage.lifetime, recorded: 890, recorded_cost_usd: 18.75, estimated_cost_usd: 1.2, unestimated: 0 },
    })
    show()
    const totals = await screen.findByRole('region', { name: 'Totals' })
    expect(totals).toHaveTextContent('Cost (OpenCode) $19 + ≈ $1.20 estimated for 10 more')
    expect(totals).toHaveTextContent('API price no price data') // the thread: none recorded, no price behind it
  })

  it.each([
    [404, 'No usage data for this session’s agent.'],
    [409, 'Its computer is offline: its usage cannot be read now.'],
    [500, 'nope'],
  ])('says what a %i means', async (status, said) => {
    answer(status)
    show()
    expect(await screen.findByText(said, undefined, { timeout: 8000 })).toBeInTheDocument() // a 500 is tried again first
    expect(screen.queryByRole('button', { name: 'Retry' }) !== null).toBe(status !== 404)
  })
})

describe('the context’s states', () => {
  it('says how much of its history is read, while there is no current context yet', async () => {
    zones.length = 0
    server.use(
      http.get(`${DAEMON_URL}/v1/sessions/s1/usage`, () =>
        HttpResponse.json({ ...usage, context: null, headroom: null, history_read: 37 }),
      ),
    )
    show()
    expect(await screen.findByText('Still reading its history (37% of the log): the context shows once that is read.')).toBeInTheDocument()
  })

  it('says a context past the owner’s setting may compact on its next turn, its bar full', async () => {
    const over = { ...usage.context!, tokens: 487_000, threshold: 300_000, threshold_source: 'setting' as const, share: 1, over: true }
    server.use(http.get(`${DAEMON_URL}/v1/sessions/s1/usage`, () => HttpResponse.json({ ...usage, context: over, headroom: 0 })))
    show()
    expect(await screen.findByText(/Past your setting of 300k: it may compact on its next turn/)).toBeInTheDocument()
    expect(screen.getByRole('meter')).toHaveAttribute('aria-valuenow', '100')
  })
})

describe('asking the PM', () => {
  it('can be asked only of one session holding the project’s hand-off role', () => {
    const roles = (role: string, sessions: number) => ({ default_role: role, roles: [{ role, sessions }] })
    expect(askBlocked(null, undefined)).toBe('This session has no project to ask in.')
    expect(askBlocked('acme/x', { default_role: null, roles: [] })).toMatch(/has no default hand-off role/)
    expect(askBlocked('acme/x', roles('PM', 0))).toBe('No session holds PM in acme/x now.')
    expect(askBlocked('acme/x', roles('PM', 2))).toMatch(/^2 sessions hold PM/)
    expect(askBlocked('acme/x', { default_role: 'pm', roles: [{ role: 'PM', sessions: 1 }] })).toBeNull()
  })

  it('is disabled, saying why, without a hand-off role', async () => {
    answer()
    targets(null)
    show()
    expect(await screen.findByText(/has no default hand-off role/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Ask about this session' })).toBeDisabled()
  })

  it('sends nothing until confirmed, then hands the note to the role as an Inbox item', async () => {
    answer()
    const sent: unknown[] = []
    server.use(
      http.post(`${DAEMON_URL}/v1/inbox`, async ({ request }) => {
        sent.push(['item', await request.json()])
        return HttpResponse.json({ id: 7, text: '', status: 'open' })
      }),
      http.post(`${DAEMON_URL}/v1/inbox/7/hand`, async ({ request }) => {
        sent.push(['hand', await request.json()])
        return HttpResponse.json({ id: 7, text: '', status: 'handed' })
      }),
    )
    show()
    const ask = await screen.findByRole('button', { name: 'Ask PM about this session' })
    await waitFor(() => expect(ask).toBeEnabled())
    fireEvent.click(ask)
    const confirm = await screen.findByRole('alertdialog')
    expect(confirm).toHaveTextContent('Ask PM about photo-album TL?')
    expect(confirm).toHaveTextContent('Context: 344k of 400k (approximate).')
    fireEvent.click(within(confirm).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(sent).toEqual([]) // cancelled: nothing went

    fireEvent.click(ask)
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /Send/ }))
    await screen.findByText('Sent to PM in acme/photo-album, and kept in your Inbox.')
    expect(sent).toEqual([
      ['item', { project: 'acme/photo-album', text: expect.stringContaining('"photo-album TL" (s1)') }],
      ['hand', { project: 'acme/photo-album', role: 'PM' }],
    ])
  })
})

describe('the prompt cache', () => {
  const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString()
  const withCache = (minutes: number, fresh_start_tokens: number | null = 25_000) => {
    const cache = { ttl_seconds: 3600, expires_at: at(minutes), premium: true }
    usage.context = { ...usage.context!, cache, fresh_start_tokens }
  }
  const before = usage.context
  afterEach(() => {
    usage.context = before
  })

  it('is left out where its lifetime is not known', async () => {
    answer()
    show()
    await screen.findByRole('region', { name: 'Current context' })
    expect(screen.queryByRole('region', { name: 'Prompt cache' })).toBeNull()
  })

  it('warm: counts down and advises compacting while cached, never doing it', async () => {
    withCache(24)
    answer()
    show()
    const cache = await screen.findByRole('region', { name: 'Prompt cache' })
    expect(cache).toHaveTextContent('Cache: 23 min left')
    expect(cache).toHaveTextContent('Next message reads ~344k from cache')
    expect(cache).toHaveTextContent('Compact now while cached')
  })

  it('expired: Fresh start shows the words it will send, and sends them only once confirmed', async () => {
    withCache(-180)
    answer()
    const posted: string[] = []
    server.use(
      http.get(`${DAEMON_URL}/v1/sessions/s1/fresh-start`, () =>
        HttpResponse.json({ session_id: 's1', message: 'Your conversation was cleared to save cost. Your role: TL.' }),
      ),
      http.post(`${DAEMON_URL}/v1/sessions/s1/fresh-start`, () => {
        posted.push('s1')
        return HttpResponse.json(
          { session_id: 's1', message: 'Your conversation was cleared to save cost. Your role: TL.' },
          { status: 202 },
        )
      }),
    )
    show()
    const cache = await screen.findByRole('region', { name: 'Prompt cache' })
    expect(cache).toHaveTextContent('Cache expired 3 h ago')
    expect(cache).toHaveTextContent('Next message rewrites ~344k tokens · Fresh start ~25k')
    expect(cache).toHaveTextContent('Fresh start is cheaper')
    fireEvent.click(within(cache).getByRole('button', { name: 'Fresh start' }))
    const confirm = await screen.findByRole('alertdialog')
    expect(await within(confirm).findByText('Your conversation was cleared to save cost. Your role: TL.')).toBeInTheDocument()
    expect(posted).toEqual([])
    const go = within(confirm).getByRole('button', { name: /Start fresh/ })
    await waitFor(() => expect(go).toBeEnabled())
    fireEvent.click(go)
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(posted).toEqual(['s1'])
  })

  it('says why it cannot start fresh now, its action off', async () => {
    withCache(-180)
    answer()
    server.use(
      http.get(`${DAEMON_URL}/v1/sessions/s1/fresh-start`, () =>
        HttpResponse.json({ detail: 'it is at work: wait until it is idle' }, { status: 409 }),
      ),
    )
    show()
    fireEvent.click(within(await screen.findByRole('region', { name: 'Prompt cache' })).getByRole('button', { name: 'Fresh start' }))
    const confirm = await screen.findByRole('alertdialog')
    expect(await within(confirm).findByText('Not now: it is at work: wait until it is idle')).toBeInTheDocument()
    expect(within(confirm).getByRole('button', { name: /Start fresh/ })).toBeDisabled()
  })

  it('offers no Fresh start where the session cannot, or while one is under way', async () => {
    withCache(-180)
    answer()
    show(wholeSession({ ...session, fresh_start: 'clearing' }))
    const cache = await screen.findByRole('region', { name: 'Prompt cache' })
    expect(within(cache).queryByRole('button', { name: 'Fresh start' })).toBeNull()
  })
})
