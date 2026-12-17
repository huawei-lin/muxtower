import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAttachPickers } from '@/lib/attach-picker'
import type { Attachment } from '@/lib/api/types'
import { UploadError } from '../api/use-upload-attachment'
import { useDrafts } from '../store'
import { useDaemonsStore } from '@/lib/daemons/store'
import { attachmentDraft, forgetSessionAttachments, forgetAttachments, MAX_DRAFTS } from '@/lib/attachment-drafts'
import { InputBar } from './input-bar'

const mutate = vi.fn((_body: unknown, options?: { onSuccess?: () => void; onError?: () => void }) => options?.onSuccess?.())
const mutateAsync = vi.fn(async (body: unknown) => mutate(body))
vi.mock('../api/use-terminal', () => ({
  useSendInput: () => ({ mutate, mutateAsync, isPending: false, isError: false }),
  useAcceptSuggestion: () => ({ mutate: vi.fn(), isPending: false, reset: vi.fn(), isError: false, error: null }),
}))
// Each upload waits until the test answers it.
type Upload = {
  signal: AbortSignal
  file: File
  progress: (sent: number, total: number) => void
  ok: (a: Attachment) => void
  fail: (e: unknown) => void
}
const uploads: Upload[] = []
vi.mock('../api/use-upload-attachment', async (actual) => ({
  ...(await actual<typeof import('../api/use-upload-attachment')>()),
  useUploadAttachment: () => (file: File, progress: Upload['progress'], signal: AbortSignal) =>
    new Promise<Attachment>((ok, fail) => uploads.push({ file, progress, ok, fail, signal })),
}))

beforeEach(() => {
  mutate.mockClear()
  useDaemonsStore.setState({ daemons: [] })
  uploads.length = 0
  useDrafts.setState({ drafts: {}, quotes: {}, filled: {} })
  forgetAttachments(() => true)
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} })) // a desktop
})
afterEach(() => vi.unstubAllGlobals())

const box = () => screen.getByRole('textbox', { name: 'Message the agent' })
const chip = (name: RegExp) => within(screen.getByRole('list', { name: 'Files' })).getByRole('group', { name })
const made = (name: string, size = 200, type = 'application/pdf') => new File([new Uint8Array(size)], name, { type })
const attachment = (id: string, name: string): Attachment => ({
  id,
  name,
  size: 200,
  media_type: 'application/pdf',
  path: `/tmp/${id}/${name}`,
})
const settle = () => act(async () => new Promise((r) => setTimeout(r, 0)))

async function paste(...files: File[]) {
  await act(async () => {
    fireEvent.paste(box(), { clipboardData: { files } })
  })
}

it('uploads a file at once: its chip shows the progress, becomes ready, and goes by id with the words', async () => {
  render(<InputBar daemonId="nas" sessionId="s1" images />)
  await paste(made('launch-plan.pdf'))
  expect(uploads).toHaveLength(1)
  expect(chip(/launch-plan\.pdf, uploading, 0%/)).toBeTruthy()
  act(() => uploads[0]!.progress(100, 200))
  expect(screen.getByRole('progressbar', { name: 'Uploading launch-plan.pdf' })).toHaveAttribute('aria-valuenow', '50')
  expect(screen.getByRole('button', { name: 'Uploading…' })).toHaveTextContent('Uploading…')
  await act(async () => uploads[0]!.ok(attachment('a1', 'launch-plan.pdf')))
  expect(chip(/launch-plan\.pdf, 200 B/)).toBeTruthy()
  expect(screen.queryByRole('progressbar')).toBeNull()
  fireEvent.change(box(), { target: { value: 'read this' } })
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Send' })))
  await vi.waitFor(() => expect(mutate).toHaveBeenCalled())
  expect(mutate.mock.calls[0]![0]).toEqual({ text: 'read this', enter: true, images: [], attachments: ['a1'] })
  expect(screen.queryByRole('list', { name: 'Files' })).toBeNull() // sent: the chips clear
  expect(box()).toHaveValue('')
})

it('Send waits for uploads still on their way, then sends with them', async () => {
  render(<InputBar daemonId="nas" sessionId="s1" />)
  fireEvent.change(box(), { target: { value: 'both logs' } })
  await paste(made('server.log', 300, 'text/plain'), made('client.log', 300, 'text/plain'))
  await act(async () => uploads[0]!.ok(attachment('a1', 'server.log')))
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Uploading…' })))
  expect(mutate).not.toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Uploading…, sends when done' })).toBeTruthy()
  await act(async () => uploads[1]!.ok(attachment('a2', 'client.log')))
  await settle()
  await vi.waitFor(() => expect(mutate).toHaveBeenCalledOnce())
  expect(mutate.mock.calls[0]![0]).toMatchObject({ text: 'both logs', attachments: ['a1', 'a2'] })
})

it('says why an upload failed on its chip; one that got no answer can be retried; none holds back the rest', async () => {
  render(<InputBar daemonId="nas" sessionId="s1" />)
  await paste(made('dump.bin'), made('notes.txt'), made('report.pdf'))
  await act(async () => uploads[0]!.fail(new UploadError('refused', 'Too large: over 25 MB')))
  await act(async () => uploads[1]!.fail(new UploadError('network', 'Upload failed')))
  await act(async () => uploads[2]!.ok(attachment('a3', 'report.pdf')))
  expect(within(chip(/dump\.bin/)).getByText('Too large: over 25 MB')).toBeTruthy()
  expect(within(chip(/dump\.bin/)).queryByRole('button', { name: 'Retry' })).toBeNull() // retrying would not help
  expect(chip(/notes\.txt/)).toHaveTextContent('Upload failed·Retry')
  fireEvent.click(within(chip(/notes\.txt/)).getByRole('button', { name: 'Retry' }))
  expect(uploads).toHaveLength(4) // tried again
  expect(chip(/notes\.txt, uploading/)).toBeTruthy()
  await act(async () => uploads[3]!.fail(new UploadError('refused', 'this session takes pictures only')))
  expect(within(chip(/notes\.txt/)).getByText('this session takes pictures only')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Remove dump.bin' }))
  expect(screen.queryByRole('group', { name: /dump\.bin/ })).toBeNull()
  // The failed one is no reason to wait: Send sends what is ready.
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Send' })))
  await vi.waitFor(() => expect(mutate).toHaveBeenCalled())
  expect(mutate.mock.calls[0]![0]).toMatchObject({ text: '', attachments: ['a3'] })
})

it('takes up to as many files as pictures, and says how many it took', async () => {
  render(<InputBar daemonId="nas" sessionId="s1" />)
  await paste(...['a', 'b', 'c', 'd', 'e', 'f'].map((n) => made(`${n}.csv`, 10, 'text/csv')))
  expect(uploads).toHaveLength(4)
  expect(screen.getByText('Up to 4 files in a message: added 4 of 6.')).toBeTruthy()
})

it('sends a picture as a file where the session takes no pictures', async () => {
  render(<InputBar daemonId="nas" sessionId="s1" />)
  await paste(made('screenshot.png', 50, 'image/png'))
  expect(uploads.map((u) => u.file.name)).toEqual(['screenshot.png'])
  expect(screen.queryByRole('list', { name: 'Pictures' })).toBeNull()
})

it('gives ⌘K its picker while it shows', () => {
  const { unmount } = render(<InputBar daemonId="nas" sessionId="s1" />)
  const click = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {})
  useAttachPickers.getState().pickers['nas/s1']!()
  expect(click).toHaveBeenCalled()
  expect((click.mock.contexts[0] as HTMLInputElement).accept).toBe('')
  unmount()
  expect(useAttachPickers.getState().pickers['nas/s1']).toBeUndefined()
})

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
