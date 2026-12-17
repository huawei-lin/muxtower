import { render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { SearchStatus } from './search-status'

beforeEach(() =>
  server.use(
    http.get(`${DAEMON_URL}/v1/search/status`, () =>
      HttpResponse.json({
        here: { state: 'caught_up', size_bytes: 23_700_000 },
        nodes: [
          { node: 'mac', status: { state: 'off', size_bytes: 0 } },
          { node: 'silly', status: null },
        ],
      }),
    ),
  ),
)

it("says the picked machine's index in one line: the hub's own, a node's, an offline node's", async () => {
  const daemon = addDaemon()
  const { rerender } = render(<SearchStatus daemonId={daemon.id} />, { wrapper: wrapper() })
  expect(await screen.findByRole('status', { name: 'Search index' })).toHaveTextContent('Index: Caught up · 24 MB')
  rerender(<SearchStatus daemonId={daemon.id} node="mac" />)
  expect(screen.getByRole('status', { name: 'Search index' })).toHaveTextContent('Index on mac: Off')
  rerender(<SearchStatus daemonId={daemon.id} node="silly" />)
  expect(screen.getByRole('status', { name: 'Search index' })).toHaveTextContent('Index on silly: Offline')
  expect(screen.queryByRole('link')).toBeNull()
})
