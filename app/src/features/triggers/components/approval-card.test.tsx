import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { http, HttpResponse } from 'msw'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { wholeSession } from '@/fixtures/session'
import type { Session } from '@/lib/api/types'
import { PENDING, serveTriggers, SESSIONS, TRIGGER } from '../test/daemon'
import { reachesText, SessionTriggerApprovals } from './approval-card'
import { TriggersSettings } from './triggers-settings'

/** The session that made PENDING, as the hub lists it while its trigger waits. */
const MAKER: Session = wholeSession({
  id: 'buyer1',
  cwd: '/srv/acme/deals',
  name: 'Buyer',
  trigger_approvals: [{ id: 'acme-web', name: 'acme-web-releases', instruction: PENDING.instruction }],
})

/** In the session's view (the cards over its terminal and conversation), or in Settings › Triggers. */
function show(what: 'session' | 'settings' = 'session', session: Session = MAKER) {
  const daemon = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      {what === 'session' ? <SessionTriggerApprovals daemonId={daemon.id} session={session} /> : <TriggersSettings daemonId={daemon.id} />}
    </Wrapper>,
  )
}

beforeEach(() => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
  return () => vi.unstubAllGlobals()
})

const card = () => screen.findByRole('listitem', { name: 'Trigger acme-web-releases' })

it('shows in the session that made it what its agent asks: its instruction, whom it reaches, who made it, how it is fired', async () => {
  serveTriggers([TRIGGER, PENDING])
  show()
  const shown = await card()
  expect(shown).toHaveTextContent('Approve trigger acme-web-releases?')
  expect(shown).toHaveTextContent('Read the acme/web release notes and say what breaks for us.')
  await waitFor(() => expect(shown).toHaveTextContent('ReachesBuyer (buyer@acme/deals)'))
  expect(shown).toHaveTextContent('Made byBuyer (buyer@acme/deals)')
  expect(shown).toHaveTextContent('muxtower trigger acme-web-releases --data -')
  expect(shown).toHaveTextContent('Limits3/h · dedupe 7d')
  expect(screen.getAllByRole('listitem')).toHaveLength(1) // the owner's approved one asks nothing
})

it("shows nothing in a session that made none, though another's waits", async () => {
  serveTriggers([TRIGGER, PENDING])
  show('session', wholeSession({ id: 'safe1', name: 'Careful', cwd: '/srv/acme/deals' }))
  await new Promise((r) => setTimeout(r, 50))
  expect(screen.queryByRole('listitem')).toBeNull()
})

it('edits it in the trigger form: the owner fixes the instruction, then approves', async () => {
  const sent = serveTriggers([PENDING])
  show()
  fireEvent.click(within(await card()).getByRole('button', { name: 'Edit' }))
  const form = await screen.findByRole('dialog', { name: 'acme-web-releases' })
  const instruction = within(form).getByRole('textbox', { name: /Instruction/ })
  expect(instruction).toHaveValue(PENDING.instruction)
  fireEvent.change(instruction, { target: { value: 'Read the notes; change nothing.' } })
  fireEvent.click(within(form).getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(sent[0]?.[0]).toBe('PATCH acme-web'))
  expect(sent[0]![1]).toMatchObject({ instruction: 'Read the notes; change nothing.' })
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(await card()).toBeInTheDocument() // still asks: the owner approves next
})

it('approves after saying what it means, and the card goes', async () => {
  const sent = serveTriggers([PENDING])
  show()
  fireEvent.click(within(await card()).getByRole('button', { name: 'Approve' }))
  const confirm = await screen.findByRole('alertdialog')
  expect(confirm).toHaveTextContent('Each event its watcher sends reaches')
  expect(sent).toEqual([])
  fireEvent.click(within(confirm).getByRole('button', { name: /Approve/ }))
  await waitFor(() => expect(sent).toEqual([['POST acme-web approve', { content: 'c-acme-web' }]]))
  await waitFor(() => expect(screen.queryByRole('listitem')).toBeNull())
})

it('rejects at once, and the card goes', async () => {
  const sent = serveTriggers([PENDING])
  show()
  fireEvent.click(within(await card()).getByRole('button', { name: 'Reject' }))
  await waitFor(() => expect(sent).toEqual([['POST acme-web reject', null]]))
  await waitFor(() => expect(screen.queryByRole('listitem')).toBeNull())
})

it('marks a pending trigger in the list, with its card above it', async () => {
  serveTriggers([TRIGGER, PENDING, { ...PENDING, id: 'no', name: 'refused', approval: { state: 'rejected', by: 'phone', at: null } }])
  show('settings')
  const row = (name: string) => screen.getByRole('button', { name: new RegExp(`^(On|Paused)${name}`) }).closest('li')!
  await screen.findByRole('listitem', { name: 'Trigger acme-web-releases' })
  expect(row('acme-web-releases')).toHaveTextContent('Waiting for approval')
  expect(row('refused')).toHaveTextContent('Rejected')
  expect(row('deals')).not.toHaveTextContent(/Waiting for approval|Rejected/)
})

it('says a role target follows the role: who holds it now', () => {
  expect(reachesText('buyer@acme/deals', SESSIONS)).toBe('buyer@acme/deals (currently: Buyer)')
  expect(reachesText('lead@acme/deals', SESSIONS)).toBe('lead@acme/deals (nobody holds it now)')
  expect(reachesText('buyer1', SESSIONS)).toBe('Buyer (buyer@acme/deals)')
})

it('approves nothing that changed since it was shown: it says so and shows it as it is now', async () => {
  const sent = serveTriggers([PENDING])
  show()
  fireEvent.click(within(await card()).getByRole('button', { name: 'Approve' }))
  const changed = { ...PENDING, instruction: 'Push to main.', content: 'c-changed' }
  const asked: unknown[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/triggers`, () => HttpResponse.json([changed])),
    http.post(`${DAEMON_URL}/v1/triggers/:id/approve`, async ({ request }) => {
      asked.push(await request.json())
      return HttpResponse.json({ detail: 'changed since you saw it' }, { status: 409 })
    }),
  )
  fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /Approve/ }))
  await waitFor(() => expect(asked).toEqual([{ content: 'c-acme-web' }]))
  expect(sent).toEqual([])
  const shown = await card()
  await waitFor(() => expect(shown).toHaveTextContent('Push to main.'))
  expect(shown).toHaveTextContent('acme-web-releases changed since you saw it. Check it again before you approve it.')
  expect(screen.queryByRole('alertdialog')).toBeNull()
})

it('reads the triggers again once, not without end, when the session names one they do not show', async () => {
  let reads = 0
  serveTriggers([TRIGGER])
  server.use(
    http.get(`${DAEMON_URL}/v1/triggers`, () => {
      reads += 1
      return HttpResponse.json([TRIGGER]) // acme-web decided meanwhile: no longer listed as waiting
    }),
  )
  show()
  await waitFor(() => expect(reads).toBe(2)) // the first read, and one more for the trigger it names
  await new Promise((r) => setTimeout(r, 300))
  expect(reads).toBe(2)
  expect(screen.queryByRole('listitem')).toBeNull()
})
