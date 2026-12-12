import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import type { PendingAction } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { PanelStrip } from './panel-strip'

const panel: PendingAction = { state: 'idle', kind: 'panel', detail: null, tool_name: null, recommended: null, questions: [], options: [] }

it('the agent’s own panel: one plain line and Esc to close it, no choices', async () => {
  let denied = 0
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/deny`, () => {
      denied += 1
      return HttpResponse.json({ session_id: 's1', state: 'idle', option: null })
    }),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
  )
  const { id } = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <PanelStrip daemonId={id} sessionId="s1" pending={panel} />
    </Wrapper>,
  )
  expect(screen.getAllByRole('button')).toHaveLength(1)
  const close = screen.getByRole('button', { name: /Settings open in the terminal.*Close \(Esc\)/ })
  fireEvent.click(close)
  await waitFor(() => expect(denied).toBe(1))
})
