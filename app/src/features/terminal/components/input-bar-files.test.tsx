import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { useAttachPickers } from '@/lib/attach-picker'
import { attachment, box, chip, made, mutate, paste, settle, uploads } from '../test/input-files'
import { UploadError } from '../api/use-upload-attachment'
import { InputBar } from './input-bar'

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

it('lets the photo picker select videos (mp4 with preview, mov as a file) and upload them', async () => {
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:vid', revokeObjectURL: () => undefined }))
  render(<InputBar daemonId="nas" sessionId="s1" images />)
  const library = document.querySelector<HTMLInputElement>('input[data-picker="photos"]')!
  expect(library.accept).toBe('image/*,video/*')
  const mp4 = made('demo.mp4', 400, 'video/mp4')
  const mov = made('clip.MOV', 500, 'video/quicktime')
  await act(async () => {
    fireEvent.change(library, { target: { files: [mp4, mov] } })
  })
  expect(uploads.map((u) => u.file.name)).toEqual(['demo.mp4', 'clip.MOV'])
  expect(screen.getByRole('button', { name: 'Play demo.mp4' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Play clip.MOV' })).toBeNull()
  expect(chip(/clip\.MOV, uploading/)).toBeTruthy()
  await act(async () => {
    uploads[0]!.ok(attachment('v1', 'demo.mp4'))
    uploads[1]!.ok(attachment('v2', 'clip.MOV'))
  })
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Send' })))
  await vi.waitFor(() => expect(mutate).toHaveBeenCalledOnce())
  expect(mutate.mock.calls[0]![0]).toEqual({ text: '', enter: true, images: [], attachments: ['v1', 'v2'] })
})

it('splits a mixed photo + video pick from the photo picker into images and file attachments', async () => {
  vi.stubGlobal('createImageBitmap', async () => ({ width: 100, height: 100, close() {} }))
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:media', revokeObjectURL: () => undefined }))
  render(<InputBar daemonId="nas" sessionId="s1" images />)
  const library = document.querySelector<HTMLInputElement>('input[data-picker="photos"]')!
  const photo = made('shot.png', 120, 'image/png')
  const video = made('screen.mp4', 600, 'video/mp4')
  await act(async () => {
    fireEvent.change(library, { target: { files: [photo, video] } })
  })
  await screen.findByRole('img', { name: 'Picture 1' })
  expect(uploads.map((u) => u.file.name)).toEqual(['screen.mp4'])
  await act(async () => uploads[0]!.ok(attachment('v1', 'screen.mp4')))
  fireEvent.change(box(), { target: { value: 'check both' } })
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Send' })))
  await vi.waitFor(() => expect(mutate).toHaveBeenCalledOnce())
  expect(mutate.mock.calls[0]![0]).toMatchObject({
    text: 'check both',
    enter: true,
    images: [{ media_type: 'image/png' }],
    attachments: ['v1'],
  })
})
