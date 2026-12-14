import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it } from 'vitest'
import { http, HttpResponse } from 'msw'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import type { CliConfirmation } from '@/lib/api/types'
import { CliConfirmations } from './cli-confirmations'

const ASKED: CliConfirmation = {
  id: 'c1',
  action: 'pair_code',
  what: "make a pairing code (the app shows it, to match the terminal's)",
  code: 'K7QM-3XPA',
  state: 'pending',
  created_at: '2026-10-27T01:00:00Z',
  expires_at: '2026-10-27T01:05:00Z',
  error: null,
}

function show(waiting: CliConfirmation[]) {
  const decided: string[] = []
  let list = waiting
  server.use(
    http.get(`${DAEMON_URL}/v1/confirmations`, () => HttpResponse.json(list)),
    http.post(`${DAEMON_URL}/v1/confirmations/:id/:decision`, ({ params }) => {
      decided.push(`${params.id} ${params.decision}`)
      list = []
      const state = params.decision === 'allow' ? 'allowed' : 'denied'
      return HttpResponse.json({ ...ASKED, state })
    }),
  )
  addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <CliConfirmations />
    </Wrapper>,
  )
  return decided
}

const card = () => screen.findByRole('listitem', { name: /^Allow: make a pairing code/ })

it('shows what the muxtower command asks, its code to match, and that only the owner at that terminal should allow it', async () => {
  show([ASKED])
  const shown = await card()
  expect(shown).toHaveTextContent('Allow the muxtower command on box?')
  expect(shown).toHaveTextContent("It asks to make a pairing code (the app shows it, to match the terminal's).")
  expect(screen.getByLabelText('Its code')).toHaveTextContent('K7QM-3XPA')
  expect(shown).toHaveTextContent("Allow it only if you are at that machine's terminal now and asked for it yourself")
  expect(shown).toHaveTextContent('an agent there can ask too')
})

it('allows or denies it, and it goes', async () => {
  const decided = show([ASKED])
  fireEvent.click(await screen.findByRole('button', { name: /Allow/ }))
  await waitFor(() => expect(decided).toEqual(['c1 allow']))
  await waitFor(() => expect(screen.queryByRole('listitem')).toBeNull())
})

it('says nothing when nothing waits', async () => {
  show([])
  await waitFor(() => expect(screen.getByRole('list', { name: 'The muxtower command asks' })).toBeEmptyDOMElement())
})
