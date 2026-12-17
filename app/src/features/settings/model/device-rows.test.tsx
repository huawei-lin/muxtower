import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { useSessionTabs } from '@/features/sessions/tabs-store'
import { useDaemonsStore } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { deviceRow } from './device-rows'

const push = vi.hoisted(() => {
  const state = { fail: null as string | null }
  const mutation = () => ({
    isPending: false,
    mutate: (_on: boolean, o?: { onSuccess?: () => void; onError?: (e: Error) => void }) =>
      state.fail ? o?.onError?.(new Error(state.fail)) : o?.onSuccess?.(),
  })
  return { state, mutation }
})
vi.mock('@/features/push/api/use-push', () => ({
  pushSupport: () => 'ok',
  usePushEnabled: () => ({ data: true, isPending: false }),
  useTogglePush: push.mutation,
  useSetPushDone: push.mutation,
}))

beforeEach(() => {
  push.state.fail = null
  useDaemonsStore.setState({
    daemons: [
      { id: 'h1', name: 'nas', url: 'https://nas.example', token: 't' } as Daemon,
      { id: 'h2', name: 'box2', url: 'https://box2.example', token: 't' } as Daemon,
    ],
  })
})

it('a push change that fails says why under its row, by daemon; one that goes through clears it', () => {
  const Push = deviceRow('device.push')!.Row
  render(<Push />)
  push.state.fail = 'The browser refused notifications'
  fireEvent.click(screen.getByRole('switch', { name: 'Notify me when an agent needs you: box2' }))
  expect(screen.getByRole('alert')).toHaveTextContent('box2: The browser refused notifications')
  push.state.fail = null
  fireEvent.click(screen.getByRole('switch', { name: 'Notify me when an agent needs you: box2' }))
  expect(screen.queryByRole('alert')).toBeNull()
})

it('so does "also when it finishes"', () => {
  useDaemonsStore.setState({ daemons: [{ id: 'h1', name: 'nas', url: 'https://nas.example', token: 't' } as Daemon] })
  const Done = deviceRow('device.push_done')!.Row
  render(<Done />)
  push.state.fail = 'Not saved'
  fireEvent.click(screen.getByRole('switch', { name: 'Also when an agent finishes' }))
  expect(screen.getByRole('alert')).toHaveTextContent(/^Not saved$/)
})

it('toggles the session tabs browser preference from settings', () => {
  useSessionTabs.setState({ enabled: true })
  const SessionTabs = deviceRow('device.session_tabs')!.Row
  render(<SessionTabs />)
  const toggle = screen.getByRole('switch', { name: 'Open sessions in tabs' })
  expect(toggle).toHaveAttribute('aria-checked', 'true')
  fireEvent.click(toggle)
  expect(useSessionTabs.getState().enabled).toBe(false)
  fireEvent.click(toggle)
  expect(useSessionTabs.getState().enabled).toBe(true)
})
