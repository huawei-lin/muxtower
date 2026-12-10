import { http, HttpResponse } from 'msw'
import type { Firing, Session, StartMode, Trigger } from '@/lib/api/types'
import { DAEMON_URL, server } from '@/test/server'

/** Made-up triggers for the tests. */
export const TRIGGER: Trigger = {
  id: 'deals', name: 'deals', enabled: true, action: { kind: 'deliver', to: 'buyer@acme/deals' },
  filter: [{ field: 'deal.price', op: 'regex', value: '^[0-9]\\.' }], dedupe: { days: 7, field: null }, rate_per_hour: 3,
  content: 'c-deals', origin: { kind: 'owner', session_id: null }, approval: { state: 'approved', by: 'phone', at: '2026-11-01T00:00:00Z' },
  created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-02T00:00:00Z',
  last_fired_at: new Date(Date.now() - 12 * 60_000).toISOString(), last_outcome: 'failed',
} // prettier-ignore

/** One an agent (the session `buyer1`) made, waiting for the owner's approval. */
export const PENDING: Trigger = {
  ...TRIGGER, id: 'acme-web', name: 'acme-web-releases', action: { kind: 'deliver', to: 'buyer1' }, content: 'c-acme-web',
  instruction: 'Read the acme/web release notes and say what breaks for us.',
  origin: { kind: 'agent', session_id: 'buyer1' }, approval: { state: 'pending', by: null, at: null },
  last_fired_at: null, last_outcome: null,
} // prettier-ignore

export const firing = (id: number, outcome: Firing['outcome'], more: Partial<Firing> = {}): Firing => ({
  id, trigger_id: 'deals', at: new Date(Date.now() - id * 60_000).toISOString(), via: 'webhook', outcome, bytes: 10, ...more,
}) // prettier-ignore

export const SESSIONS = [
  {
    id: 'buyer1',
    name: 'Buyer',
    team_role: 'buyer',
    project: 'acme/deals',
    runtime: 'claude-code',
    permission_mode: 'bypassPermissions',
    archived_at: null,
  },
  {
    id: 'safe1',
    name: 'Careful',
    team_role: 'careful',
    project: 'acme/deals',
    runtime: 'claude-code',
    permission_mode: 'plan',
    archived_at: null,
  },
] as unknown as Session[]

/** A hub with `triggers`; what the app sent is recorded, `[method path, body]`. */
/** The hub's start modes: claude-code held to its default, codex as set. */
export const START_MODES: StartMode[] = [
  { runtime: 'claude-code', mode: 'default', label: 'Ask before acting', configured: 'auto', held: 'auto is above it' },
  { runtime: 'codex', mode: 'on-request', label: 'Ask when it wants to', configured: 'on-request', held: null },
]

export function serveTriggers(given: Trigger[] = [TRIGGER], firings: Firing[] = [], modes: StartMode[] = START_MODES) {
  const triggers = given.map((t) => structuredClone(t))
  const sent: [string, unknown][] = []
  const record = async (label: string, request: Request) => sent.push([label, request.body ? await request.json() : null])
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json(SESSIONS)),
    http.get(`${DAEMON_URL}/v1/runtimes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/triggers`, () => HttpResponse.json(triggers)),
    http.get(`${DAEMON_URL}/v1/triggers/start-modes`, () => HttpResponse.json(modes)),
    http.post(`${DAEMON_URL}/v1/triggers`, async ({ request }) => {
      await record('POST /v1/triggers', request)
      const spec = sent.at(-1)![1] as Trigger
      return HttpResponse.json({ trigger: { ...TRIGGER, ...spec, id: spec.name }, secret: 'made-up-secret-1' }, { status: 201 })
    }),
    http.patch(`${DAEMON_URL}/v1/triggers/:id`, async ({ request, params }) => {
      await record(`PATCH ${String(params.id)}`, request)
      const t = triggers.find((x) => x.id === params.id)!
      const { clear_dedupe: _d, clear_rate: _r, ...patch } = sent.at(-1)![1] as Record<string, unknown>
      Object.assign(t, patch, { updated_at: new Date().toISOString() })
      return HttpResponse.json(t)
    }),
    http.delete(`${DAEMON_URL}/v1/triggers/:id`, ({ params }) => {
      sent.push([`DELETE ${String(params.id)}`, null])
      return new HttpResponse(null, { status: 204 })
    }),
    http.post(`${DAEMON_URL}/v1/triggers/:id/:decision`, async ({ params, request }) => {
      const decision = String(params.decision)
      if (decision !== 'approve' && decision !== 'reject') return undefined
      await record(`POST ${String(params.id)} ${decision}`, request)
      const t = triggers.find((x) => x.id === params.id)!
      const seen = (sent.at(-1)![1] as { content?: string } | null)?.content
      if (decision === 'approve' && seen !== t.content) return HttpResponse.json({ detail: 'changed' }, { status: 409 })
      t.approval = { state: decision === 'approve' ? 'approved' : 'rejected', by: 'phone', at: new Date().toISOString() }
      return HttpResponse.json(t)
    }),
    http.get(`${DAEMON_URL}/v1/triggers/:id/firings`, () => HttpResponse.json(firings)),
    http.post(`${DAEMON_URL}/v1/triggers/:id/secret`, () => HttpResponse.json({ secret: 'made-up-secret-2' })),
    http.post(`${DAEMON_URL}/v1/triggers/:id/test`, async ({ request }) => {
      await record('POST test', request)
      return HttpResponse.json(firing(99, 'failed', { via: 'test', detail: 'not built yet' }))
    }),
  )
  return sent
}
