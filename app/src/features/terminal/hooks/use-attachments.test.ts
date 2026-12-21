import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { attachmentDraft, forgetAttachments, forgetEndedAttachments, forgetSessionAttachments, MAX_DRAFTS } from '@/lib/attachment-drafts'
import type { Session } from '@/lib/api/types'
import { shrink } from '../images'
import { takeAttachments, useAttachments } from './use-attachments'

vi.mock('../images', async (actual) => ({
  ...(await actual<typeof import('../images')>()),
  shrink: vi.fn(),
}))

const shot = new File(['picture'], 'picture.png', { type: 'image/png' })
const resized = { blob: shot, type: 'image/png' } as const
const create = vi.fn()
const revoke = vi.fn()
beforeEach(() => {
  let id = 0
  create.mockReset().mockImplementation(() => `blob:preview-${++id}`)
  revoke.mockReset()
  vi.stubGlobal(
    'URL',
    class extends URL {
      static createObjectURL = create
      static revokeObjectURL = revoke
    },
  )
  vi.mocked(shrink).mockReset().mockResolvedValue(resized)
})
afterEach(() => {
  forgetAttachments(() => true)
  vi.unstubAllGlobals()
})

const show = () => renderHook((key: string) => useAttachments(key), { initialProps: 'hub/s1' })

it('a picture finishing on another hub stays with its own draft, then releases its preview on removal', async () => {
  const { result, rerender } = show()
  let added!: Promise<void>
  act(() => {
    added = result.current.add([shot])
  })
  rerender('other/s1')
  await act(async () => added)
  expect(result.current.items).toEqual([])
  expect(result.current.pending).toBe(0)
  expect(revoke).not.toHaveBeenCalled()
  rerender('hub/s1')
  expect(result.current.items[0]?.preview).toBe('blob:preview-1')
  act(() => result.current.remove(result.current.items[0]!.id))
  expect(revoke).toHaveBeenCalledExactlyOnceWith('blob:preview-1')
  expect(attachmentDraft('hub/s1')).toBeUndefined()
})

it('late image decoding cannot recreate a discarded draft or decrement a newer reservation', async () => {
  const { result } = show()
  let resolve!: (value: typeof resized) => void
  vi.mocked(shrink).mockReturnValueOnce(
    new Promise((done) => {
      resolve = done
    }),
  )
  let first!: Promise<void>
  act(() => {
    first = result.current.add([shot, shot])
  })
  await vi.waitFor(() => expect(shrink).toHaveBeenCalledOnce())
  act(() => forgetSessionAttachments('hub', 's1'))
  let next!: (value: typeof resized) => void
  vi.mocked(shrink).mockReturnValueOnce(
    new Promise((done) => {
      next = done
    }),
  )
  let second!: Promise<void>
  act(() => {
    second = result.current.add([shot])
  })
  await act(async () => {
    resolve(resized)
    await first
  })
  expect(result.current.pending).toBe(1)
  expect(create).not.toHaveBeenCalled()
  next(resized)
  await act(async () => second)
  expect(result.current.items).toHaveLength(1)
  expect(shrink).toHaveBeenCalledTimes(2)
})

it('revokes on send, restores a failed send with a fresh URL and ignores a failure after archive', async () => {
  const { result } = show()
  await act(async () => result.current.add([shot]))
  let first!: NonNullable<ReturnType<typeof takeAttachments>>
  act(() => {
    first = takeAttachments('hub/s1')!
  })
  expect(revoke).toHaveBeenCalledExactlyOnceWith('blob:preview-1')
  act(() => first.finish(false))
  expect(result.current.items[0]?.preview).toBe('blob:preview-2')
  let second!: NonNullable<ReturnType<typeof takeAttachments>>
  act(() => {
    second = takeAttachments('hub/s1')!
  })
  act(() => forgetEndedAttachments('hub', [{ id: 's1', archived_at: '2026-01-01T00:00:00Z' } as Session]))
  act(() => second.finish(false))
  expect(create).toHaveBeenCalledTimes(2)
  expect(revoke).toHaveBeenCalledTimes(2)
  expect(attachmentDraft('hub/s1')).toBeUndefined()
})

it('eviction releases the oldest preview, and remote archive removes only the matching hub’s draft', async () => {
  const { result, rerender } = show()
  for (let i = 0; i <= MAX_DRAFTS; i++) {
    rerender(`hub/s${i}`)
    await act(async () => result.current.add([shot]))
  }
  expect(revoke).toHaveBeenCalledExactlyOnceWith('blob:preview-1')
  act(() => {
    forgetEndedAttachments('other', [{ id: 's1', archived_at: '2026-01-01T00:00:00Z' } as Session])
    forgetEndedAttachments('hub', [])
  })
  expect(revoke).toHaveBeenCalledTimes(1)
  act(() => forgetEndedAttachments('hub', [{ id: 's1', archived_at: '2026-01-01T00:00:00Z' } as Session]))
  expect(revoke).toHaveBeenLastCalledWith('blob:preview-2')
})

it('a send that fails after eviction cannot create previews in a new draft with the same key', async () => {
  const { result, rerender } = show()
  await act(async () => result.current.add([shot]))
  let send!: NonNullable<ReturnType<typeof takeAttachments>>
  act(() => {
    send = takeAttachments('hub/s1')!
  })
  expect(revoke).toHaveBeenCalledExactlyOnceWith('blob:preview-1')
  for (let i = 0; i < MAX_DRAFTS; i++) {
    rerender(`other/s${i}`)
    await act(async () => result.current.add([shot]))
  }
  rerender('hub/s1')
  await act(async () => result.current.add([shot]))
  const current = result.current.items
  expect(send.valid()).toBe(false)
  act(() => send.finish(false))
  expect(result.current.items).toBe(current)
  expect(create).toHaveBeenCalledTimes(MAX_DRAFTS + 2)
  expect(revoke).toHaveBeenCalledTimes(2)
})

function pictureOfSize(mib: number) {
  const blob = new Blob(['picture'])
  Object.defineProperty(blob, 'size', { value: mib * 1024 * 1024 })
  vi.mocked(shrink).mockResolvedValueOnce({ blob, type: 'image/png' })
}

it('only the last composer leaving evicts an oversized draft and aborts its pending base64 read', async () => {
  const read = vi.fn()
  const abort = vi.fn()
  vi.stubGlobal(
    'FileReader',
    class {
      readAsDataURL = read
      onabort?: () => void
      onloadend?: () => void
      abort() {
        abort()
        this.onabort?.()
        this.onloadend?.()
      }
    },
  )
  const a = show()
  const b = show()
  pictureOfSize(101)
  await act(async () => a.result.current.add([shot]))
  let send!: NonNullable<ReturnType<typeof takeAttachments>>
  act(() => {
    send = takeAttachments('hub/s1')!
  })
  const cancelled = expect(send.encode()).rejects.toMatchObject({ name: 'AbortError' })
  expect(read).toHaveBeenCalledOnce()
  expect(revoke).toHaveBeenCalledExactlyOnceWith('blob:preview-1')
  a.unmount()
  expect(send.valid()).toBe(true)
  expect(abort).not.toHaveBeenCalled()
  b.rerender('other/s1')
  await cancelled
  expect(abort).toHaveBeenCalledOnce()
  expect(send.valid()).toBe(false)
  act(() => send.finish(false))
  expect(attachmentDraft('hub/s1')).toBeUndefined()
  expect(create).toHaveBeenCalledOnce()
})

it.each([true, false])('counts every outstanding send until it finishes (first finished: %s)', async (finished) => {
  const { result, rerender } = show()
  const take = async () => {
    pictureOfSize(51)
    await act(async () => result.current.add([shot]))
    let send!: NonNullable<ReturnType<typeof takeAttachments>>
    act(() => {
      send = takeAttachments('hub/s1')!
    })
    return send
  }
  const first = await take()
  const second = await take()
  if (finished) act(() => first.finish(true))
  rerender('other/s1')
  expect(first.valid()).toBe(false)
  expect(second.valid()).toBe(finished)
  act(() => second.finish(false))
  expect(attachmentDraft('hub/s1')?.pictures.length ?? 0).toBe(finished ? 1 : 0)
})
