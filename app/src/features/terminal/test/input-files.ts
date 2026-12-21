import { act, fireEvent, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'
import type { Attachment } from '@/lib/api/types'
import { useDrafts } from '../store'
import { useDaemonsStore } from '@/lib/daemons/store'
import { forgetAttachments } from '@/lib/attachment-drafts'

export const mutate = vi.fn((_body: unknown, options?: { onSuccess?: () => void; onError?: () => void }) => options?.onSuccess?.())
export const mutateAsync = vi.fn(async (body: unknown) => mutate(body))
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
export const uploads: Upload[] = []
vi.mock('../api/use-upload-attachment', async (actual) => ({
  ...(await actual<typeof import('../api/use-upload-attachment')>()),
  useUploadAttachment: () => (file: File, progress: Upload['progress'], signal: AbortSignal) =>
    new Promise<Attachment>((ok, fail) => uploads.push({ file, progress, ok, fail, signal })),
}))

beforeEach(() => {
  mutate.mockClear()
  mutateAsync.mockClear()
  useDaemonsStore.setState({ daemons: [] })
  uploads.length = 0
  useDrafts.setState({ drafts: {}, quotes: {}, filled: {} })
  forgetAttachments(() => true)
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} })) // a desktop
})
afterEach(() => vi.unstubAllGlobals())

export const box = () => screen.getByRole('textbox', { name: 'Message the agent' })
export const chip = (name: RegExp) => within(screen.getByRole('list', { name: 'Files' })).getByRole('group', { name })
export const made = (name: string, size = 200, type = 'application/pdf') => new File([new Uint8Array(size)], name, { type })
export const attachment = (id: string, name: string): Attachment => ({
  id,
  name,
  size: 200,
  media_type: 'application/pdf',
  path: `/tmp/${id}/${name}`,
})
export const settle = () => act(async () => new Promise((r) => setTimeout(r, 0)))

export async function paste(...files: File[]) {
  await act(async () => {
    fireEvent.paste(box(), { clipboardData: { files } })
  })
}
