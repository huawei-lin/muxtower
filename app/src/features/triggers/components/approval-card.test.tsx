import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { PENDING, serveTriggers, TRIGGER } from '../test/daemon'
import { TriggerApprovals } from './approval-card'
import { TriggersSettings } from './triggers-settings'

function show(what: 'approvals' | 'settings' = 'approvals') {
  const daemon = addDaemon()
  const Wrapper = wrapper()
  render(<Wrapper>{what === 'approvals' ? <TriggerApprovals daemonId={daemon.id} /> : <TriggersSettings daemonId={daemon.id} />}</Wrapper>)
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

it('shows what an agent asks: its instruction, whom it reaches, who made it, how it is fired', async () => {
  serveTriggers([TRIGGER, PENDING])
  show()
  const shown = await card()
  expect(shown).toHaveTextContent('Approve trigger acme-web-releases?')
  expect(shown).toHaveTextContent('Read the acme/web release notes and say what breaks for us.')
  await waitFor(() => expect(shown).toHaveTextContent('ReachesBuyer (buyer@acme/deals)'))
  expect(shown).toHaveTextContent('Made byBuyer (buyer@acme/deals)')
  expect(shown).toHaveTextContent('muxtower trigger acme-web-releases --data -')
  expect(screen.getAllByRole('listitem')).toHaveLength(1) // the owner's approved one asks nothing
})

it('approves after saying what it means, and the card goes', async () => {
  const sent = serveTriggers([PENDING])
  show()
  fireEvent.click(within(await card()).getByRole('button', { name: 'Approve' }))
  const confirm = await screen.findByRole('alertdialog')
  expect(confirm).toHaveTextContent('Each event its watcher sends reaches')
  expect(sent).toEqual([])
  fireEvent.click(within(confirm).getByRole('button', { name: /Approve/ }))
  await waitFor(() => expect(sent).toEqual([['POST acme-web approve', null]]))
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
