import { fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it, vi } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { ConversationView } from './conversation-view'
import { classifyFile } from './file-preview-dialog'

it('classifies markdown, plain text, binary, and oversized files safely', () => {
  const enc = new TextEncoder()
  expect(classifyFile('plan.md', enc.encode('# Hello'))).toEqual({ kind: 'markdown', text: '# Hello' })
  expect(classifyFile('script.py', enc.encode('print(1)'))).toEqual({ kind: 'text', text: 'print(1)' })
  expect(classifyFile('data.bin', new Uint8Array([0, 1, 2, 3]))).toEqual({ kind: 'binary' })
  expect(classifyFile('huge.md', new Uint8Array(2 * 1024 * 1024 + 1))).toEqual({ kind: 'too-large' })
})

it('opens a linked markdown artifact in-app from a node session and allows downloading it', async () => {
  URL.createObjectURL = vi.fn(() => 'blob:file')
  URL.revokeObjectURL = vi.fn()
  const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const daemon = addDaemon()
  let requestedPath: string | null = null
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/worker~s1/file`, ({ request }) => {
      requestedPath = new URL(request.url).searchParams.get('path')
      return new HttpResponse('# Remote Plan\n\n- Works across nodes\n', {
        headers: { 'content-type': 'application/octet-stream' },
      })
    }),
  )
  render(
    <ConversationView
      items={[{ seq: 1, kind: 'reply', text: 'Wrote [plan.md](file:///home/dev/docs/plan.md#L1-L5).' }]}
      source={{ daemonId: daemon.id, sessionId: 'worker~s1' }}
    />,
    { wrapper: wrapper() },
  )

  fireEvent.click(screen.getByRole('button', { name: 'plan.md' }))
  const dialog = await screen.findByRole('dialog', { name: 'plan.md' })
  expect(requestedPath).toBe('/home/dev/docs/plan.md')
  expect(await screen.findByText('Remote Plan')).toBeTruthy()
  expect(dialog.textContent).toContain('Works across nodes')

  fireEvent.click(screen.getByRole('button', { name: 'Download' }))
  expect(clickSpy).toHaveBeenCalledTimes(1)
  clickSpy.mockRestore()
})

it('shows plain text for code files and clear errors with retry when a node is offline', async () => {
  const daemon = addDaemon()
  let attempts = 0
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/worker~s1/file`, ({ request }) => {
      const path = new URL(request.url).searchParams.get('path')
      if (path === 'src/app.py') {
        return new HttpResponse('def main():\n    return 42\n', {
          headers: { 'content-type': 'application/octet-stream' },
        })
      }
      attempts += 1
      if (attempts === 1) {
        return HttpResponse.json({ detail: 'worker is offline' }, { status: 409 })
      }
      return new HttpResponse('# Back Online\n', { headers: { 'content-type': 'application/octet-stream' } })
    }),
  )

  render(
    <ConversationView
      items={[{ seq: 1, kind: 'reply', text: 'See [app.py](src/app.py) and [notes.md](docs/notes.md).' }]}
      source={{ daemonId: daemon.id, sessionId: 'worker~s1' }}
    />,
    { wrapper: wrapper() },
  )

  fireEvent.click(screen.getByRole('button', { name: 'app.py' }))
  expect(await screen.findByText(/def main\(\):/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))

  fireEvent.click(screen.getByRole('button', { name: 'notes.md' }))
  expect(await screen.findByText('worker is offline')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('Back Online')).toBeTruthy()
})
