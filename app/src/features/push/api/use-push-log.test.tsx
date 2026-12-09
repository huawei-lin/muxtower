import 'fake-indexeddb/auto'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { expect, it } from 'vitest'
import { logPush, pushRecord } from '@/lib/push-log'
import { PushLog } from '../components/push-log'
import { usePushClearAlert, usePushLog } from './use-push-log'

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>
)
const SCOPE = 'https://app.example/push/hub-1/'
const status = () => screen.findByText(/^Notifications:|could not be cleared/)

// One file, one IndexedDB: the cases run in order, each adding to the log.

it('says there is nothing yet, with no Details, while the log is empty', async () => {
  const { result } = renderHook(() => usePushLog(), { wrapper })
  await waitFor(() => expect(result.current.data).toEqual([]))
  render(<PushLog />, { wrapper })
  expect(await status()).toHaveTextContent('Notifications: none on this device yet')
  expect(screen.queryByRole('button', { name: 'Notification log details' })).toBeNull()
})

it('says clearing works, the log under Details, folded until asked: newest first, by short tag', async () => {
  await logPush(pushRecord('show', { kind: 'done', ref: 'hub-1', session: 's1', tag: 'hub-1:s1', scope: SCOPE, version: '' }))
  await logPush(
    pushRecord(
      'clear',
      { kind: 'clear', ref: 'hub-1', scope: SCOPE, version: '' },
      { asked: ['hub-1:s1'], present: [{ tag: 'hub-1:s1', at: 1, sentAt: null }], replaced: ['hub-1:s1'], closed: [], held: ['hub-1:s1'] },
      true,
    ),
  )
  render(<PushLog />, { wrapper })
  expect(await status()).toHaveTextContent('Notifications: clearing works (last cleared just now)')
  const details = screen.getByRole('button', { name: 'Notification log details' })
  expect(details).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('table')).toBeNull()
  fireEvent.click(details)
  expect(details).toHaveAttribute('aria-expanded', 'true')
  const rows = await screen.findAllByRole('row')
  expect(rows).toHaveLength(3)
  expect(rows[1]!.textContent).toContain('clear')
  expect(rows[1]!.textContent).toContain('1: hub-:s1')
  expect(rows[2]!.textContent).toContain('show done')
})

it('says how many could not be cleared, also in a line for where Diagnostics is folded', async () => {
  await logPush(
    pushRecord(
      'clear',
      { kind: 'clear', ref: 'hub-1', scope: SCOPE, version: '' },
      {
        asked: ['hub-1:s2', 'hub-1:s3'],
        present: [
          { tag: 'hub-1:s2', at: 1, sentAt: null },
          { tag: 'hub-1:s3', at: 1, sentAt: null },
        ],
        replaced: [],
        closed: [],
        held: [],
      },
    ),
  )
  render(<PushLog />, { wrapper })
  expect(await status()).toHaveTextContent('2 notifications could not be cleared (last just now). Details below.')
  const { result } = renderHook(() => usePushClearAlert(), { wrapper })
  await waitFor(() => expect(result.current).toBe('2 notifications could not be cleared'))
})
