import { renderHook } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { daemonKey, queryClient } from '@/lib/query'
import type { StreamStatus } from './stream-status'

const made: { onStatus: (status: StreamStatus) => void }[] = []
vi.mock('./stream', () => ({
  DaemonStream: class {
    constructor(_daemon: unknown, handlers: { onStatus: (status: StreamStatus) => void }) {
      made.push(handlers)
    }
    subscribe() {
      return () => {}
    }
    start() {}
    stop() {}
  },
}))

afterEach(() => vi.restoreAllMocks())

it('reads every shown conversation of a daemon again when its stream opens again, not when it first opens', async () => {
  const { useDaemonStreams } = await import('./streams')
  useDaemonsStore.setState({ daemons: [] })
  const id = useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' }).id
  const refetch = vi.spyOn(queryClient, 'refetchQueries').mockResolvedValue()
  const { unmount } = renderHook(() => useDaemonStreams())
  const { onStatus } = made.at(-1)!
  onStatus('connecting')
  onStatus('open')
  expect(refetch).not.toHaveBeenCalled()
  onStatus('offline') // the daemon restarted
  onStatus('connecting')
  onStatus('open')
  expect(refetch).toHaveBeenCalledTimes(1)
  expect(refetch).toHaveBeenCalledWith({ queryKey: daemonKey(id, 'conversation'), type: 'active' })
  unmount()
})
