import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { attachmentDraft, forgetSessionAttachments, MAX_DRAFTS } from '@/lib/attachment-drafts'
import { attachment, box, chip, made, mutate, mutateAsync, paste, uploads } from '../test/input-files'
import { useDrafts } from '../store'
import { InputBar } from './input-bar'

it('preserves attached files across switching sessions and remounting', async () => {
  const { rerender, unmount } = render(<InputBar daemonId="nas" sessionId="s1" images />)
  await paste(made('report.pdf'))
  await act(async () => uploads[0]!.ok(attachment('a9', 'report.pdf')))
  expect(chip(/report\.pdf, 200 B/)).toBeTruthy()

  rerender(<InputBar daemonId="nas" sessionId="s2" images />)
  expect(screen.queryByRole('list', { name: 'Files' })).toBeNull()

  unmount()
  render(<InputBar daemonId="nas" sessionId="s1" images />)
  expect(chip(/report\.pdf, 200 B/)).toBeTruthy()
})

it('keeps late progress and completion on the original hub, without sending the other hub’s draft', async () => {
  useDrafts.getState().setDraft('other/s1', 'independent')
  const { rerender } = render(<InputBar daemonId="hub" sessionId="s1" />)
  fireEvent.change(box(), { target: { value: 'first' } })
  await paste(made('first.pdf'))
  fireEvent.click(screen.getByRole('button', { name: 'Uploading…' }))
  rerender(<InputBar daemonId="other" sessionId="s1" />)
  expect(box()).toHaveValue('independent')
  expect(mutate).not.toHaveBeenCalled()
  await paste(made('second.pdf'))
  act(() => uploads[0]!.progress(150, 200))
  await act(async () => uploads[0]!.ok(attachment('a1', 'first.pdf')))
  expect(uploads[0]!.signal.aborted).toBe(false)
  expect(chip(/second.pdf, uploading, 0%/)).toBeTruthy()
  expect(screen.queryByRole('group', { name: /first.pdf/ })).toBeNull()
  rerender(<InputBar daemonId="hub" sessionId="s1" />)
  expect(box()).toHaveValue('first')
  expect(chip(/first.pdf, 200 B/)).toBeTruthy()
  expect(mutate).not.toHaveBeenCalled()
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Send' })))
  expect(mutate.mock.calls[0]![0]).toMatchObject({ text: 'first', attachments: ['a1'] })
  expect(attachmentDraft('hub/s1')).toBeUndefined()
  expect(uploads[1]!.signal.aborted).toBe(false)
})

it.each(['forget', 'replace token', 'unpair', 'archive'])(
  '%s cancels a waiting send and ignores callbacks from the old upload',
  async (action) => {
    const store = useDaemonsStore.getState()
    const hub = store.add({ name: 'hub', url: 'https://hub.example', token: 'paired' })
    render(<InputBar daemonId={hub.id} sessionId="s1" />)
    fireEvent.change(box(), { target: { value: 'keep these words' } })
    await paste(made('old.pdf'))
    fireEvent.click(screen.getByRole('button', { name: 'Uploading…' }))
    act(() => {
      if (action === 'forget') store.remove(hub.id)
      else if (action === 'archive') forgetSessionAttachments(hub.id, 's1')
      else if (action === 'unpair') store.update(hub.id, { token: null })
      else store.add({ name: hub.name, url: hub.url, token: 'replacement' })
    })
    expect(uploads[0]!.signal.aborted).toBe(true)
    expect(box()).toHaveValue('keep these words')
    expect(screen.queryByRole('list', { name: 'Files' })).toBeNull()
    await paste(made('new.pdf'))
    await act(async () => {
      uploads[0]!.progress(180, 200)
      uploads[0]!.ok(attachment('old', 'old.pdf'))
      uploads[1]!.ok(attachment('new', 'new.pdf'))
    })
    expect(chip(/new.pdf, 200 B/)).toBeTruthy()
    expect(screen.queryByRole('group', { name: /old.pdf/ })).toBeNull()
    expect(mutate).not.toHaveBeenCalled()
  },
)

it('switching to an empty session evicts an oversized draft without charging it against older small drafts', async () => {
  const { rerender } = render(<InputBar daemonId="hub" sessionId="small" />)
  await paste(made('small.pdf'))
  rerender(<InputBar daemonId="hub" sessionId="large" />)
  const large = made('large.pdf')
  Object.defineProperty(large, 'size', { value: 101 * 1024 * 1024 })
  await paste(large)
  expect(uploads[1]!.signal.aborted).toBe(false)
  rerender(<InputBar daemonId="hub" sessionId="empty" />)
  expect(uploads[1]!.signal.aborted).toBe(true)
  expect(attachmentDraft('hub/large')).toBeUndefined()
  expect(uploads[0]!.signal.aborted).toBe(false)
  rerender(<InputBar daemonId="hub" sessionId="small" />)
  expect(chip(/small.pdf, uploading/)).toBeTruthy()
})

it('evicts the least recently visited draft, ignoring late progress and completion', async () => {
  const view = (n: number) => <InputBar daemonId="hub" sessionId={String(n)} />
  const { rerender } = render(view(0))
  for (let n = 0; n < MAX_DRAFTS; n++) {
    rerender(view(n))
    await paste(made('report.pdf'))
  }
  rerender(view(0))
  act(() => uploads[1]!.progress(100, 200))
  rerender(view(MAX_DRAFTS))
  await paste(made('more.pdf'))
  expect(uploads[0]!.signal.aborted).toBe(false)
  expect(uploads[1]!.signal.aborted).toBe(true)
  await act(async () => {
    uploads[1]!.progress(150, 200)
    uploads[1]!.ok(attachment('old', 'report.pdf'))
  })
  expect(attachmentDraft('hub/1')).toBeUndefined()
})

it('restores a failed send after unmount to its own draft ahead of newer text and files', async () => {
  const { unmount } = render(<InputBar daemonId="hub" sessionId="s1" />)
  await paste(made('first.pdf'))
  await act(async () => uploads[0]!.ok(attachment('a1', 'first.pdf')))
  fireEvent.change(box(), { target: { value: 'first' } })
  let reject!: () => void
  mutateAsync.mockImplementationOnce(
    () =>
      new Promise<never>((_, fail) => {
        reject = () => fail(new Error('offline'))
      }),
  )
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Send' })))
  unmount()
  render(<InputBar daemonId="hub" sessionId="s1" />)
  fireEvent.change(box(), { target: { value: 'second' } })
  await paste(made('second.pdf'))
  await act(async () => reject())
  expect(box()).toHaveValue('first\nsecond')
  expect(chip(/first.pdf, 200 B/)).toBeTruthy()
  expect(chip(/second.pdf, uploading/)).toBeTruthy()
})

it.each(['success', 'failure'])('evicting a dispatched send leaves it alone and ignores late %s', async (outcome) => {
  const { rerender } = render(<InputBar daemonId="hub" sessionId="s1" />)
  const large = made('large.pdf')
  Object.defineProperty(large, 'size', { value: 101 * 1024 * 1024 })
  await paste(large)
  await act(async () => uploads[0]!.ok(attachment('a1', 'large.pdf')))
  fireEvent.change(box(), { target: { value: 'first' } })
  let finish!: () => void
  mutateAsync.mockImplementationOnce(
    () =>
      new Promise<void>((resolve, reject) => {
        finish = () => (outcome === 'success' ? resolve() : reject(new Error('offline')))
      }),
  )
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Send' })))
  expect(mutateAsync).toHaveBeenCalledExactlyOnceWith({ text: 'first', enter: true, images: [], attachments: ['a1'] })
  expect(attachmentDraft('hub/s1')?.sending.size).toBe(1)
  rerender(<InputBar daemonId="hub" sessionId="empty" />)
  expect(attachmentDraft('hub/s1')).toBeUndefined()
  rerender(<InputBar daemonId="hub" sessionId="s1" />)
  fireEvent.change(box(), { target: { value: 'second' } })
  await paste(made('second.pdf'))
  await act(async () => finish())
  expect(mutateAsync).toHaveBeenCalledOnce()
  expect(box()).toHaveValue('second')
  expect(chip(/second.pdf, uploading/)).toBeTruthy()
  expect(screen.queryByRole('group', { name: /large.pdf/ })).toBeNull()
})
