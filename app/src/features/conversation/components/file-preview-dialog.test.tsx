import { focusManager, onlineManager } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useFilePreviewStore } from '../file-preview-store'
import { ConversationView } from './conversation-view'
import { classifyFile } from './file-preview-dialog'

beforeEach(() => {
  useFilePreviewStore.getState().clearAll()
})

it('classifies markdown, html, svg, csv, json, media, pdf, plain text, binary, and oversized files safely', () => {
  const enc = new TextEncoder()
  expect(classifyFile('plan.md', enc.encode('# Hello'))).toEqual({ kind: 'markdown', text: '# Hello' })
  expect(classifyFile('report.html', enc.encode('<h1>Hi</h1>'))).toEqual({ kind: 'html', text: '<h1>Hi</h1>' })
  const svg = classifyFile('chart.svg', enc.encode('<svg/>'))
  expect(svg.kind).toBe('svg')
  if (svg.kind === 'svg') expect(svg.dataUrl.startsWith('data:image/svg+xml;base64,')).toBe(true)
  expect(classifyFile('data.csv', enc.encode('a,b\n1,2'))).toEqual({ kind: 'csv', text: 'a,b\n1,2', delimiter: ',' })
  expect(classifyFile('data.tsv', enc.encode('a\tb\n1\t2'))).toEqual({ kind: 'csv', text: 'a\tb\n1\t2', delimiter: '\t' })
  expect(classifyFile('out.json', enc.encode('{"a":1}'))).toEqual({ kind: 'text', text: '{\n  "a": 1\n}' })
  expect(classifyFile('shot.png', new Uint8Array([137, 80, 78, 71])).kind).toBe('image')
  expect(classifyFile('demo.mp4', new Uint8Array([0, 0, 0, 24])).kind).toBe('video')
  expect(classifyFile('clip.mp3', new Uint8Array([73, 68, 51])).kind).toBe('audio')
  expect(classifyFile('paper.pdf', enc.encode('%PDF-1.7')).kind).toBe('pdf')
  expect(classifyFile('script.py', enc.encode('print(1)'))).toEqual({ kind: 'text', text: 'print(1)' })
  expect(classifyFile('data.bin', new Uint8Array([0, 1, 2, 3]))).toEqual({ kind: 'binary' })
  expect(classifyFile('huge.md', new Uint8Array(2 * 1024 * 1024 + 1))).toEqual({ kind: 'too-large' })
})

it('opens a linked markdown artifact in-app from a node session, toggles fullscreen, and downloads it', async () => {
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
  expect(dialog.getAttribute('data-fullscreen')).toBeNull()

  fireEvent.click(screen.getByRole('button', { name: 'Full screen' }))
  expect(dialog.getAttribute('data-fullscreen')).toBe('true')
  expect(dialog.querySelector('[data-resize-handle="se"]')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Exit full screen' }))
  expect(dialog.getAttribute('data-fullscreen')).toBeNull()

  // Drag-resize bottom-right handle and double-click to reset
  vi.spyOn(dialog, 'getBoundingClientRect').mockReturnValue({
    width: 600,
    height: 480,
    top: 0,
    left: 0,
    right: 600,
    bottom: 480,
    x: 0,
    y: 0,
    toJSON: () => {},
  })
  const se = dialog.querySelector('[data-resize-handle="se"]') as HTMLElement
  expect(se).toBeTruthy()
  fireEvent.pointerDown(se, { pointerId: 1, button: 0, pointerType: 'mouse', clientX: 600, clientY: 480 })
  fireEvent.pointerMove(window, { pointerId: 1, clientX: 680, clientY: 530 })
  fireEvent.pointerUp(window, { pointerId: 1 })
  expect(dialog.style.width).toBe('760px')
  expect(dialog.style.height).toBe('580px')
  fireEvent.doubleClick(se)
  expect(dialog.style.width).toBe('')
  expect(dialog.style.height).toBe('')

  fireEvent.click(screen.getByRole('button', { name: 'Download' }))
  expect(clickSpy).toHaveBeenCalledTimes(1)
  clickSpy.mockRestore()
})

it('supports zooming linked images, playing linked videos, and rendering sandboxed HTML and CSV tables', async () => {
  URL.createObjectURL = vi.fn(() => 'blob:media')
  URL.revokeObjectURL = vi.fn()
  const daemon = addDaemon()
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/worker~s1/file`, ({ request }) => {
      const path = new URL(request.url).searchParams.get('path')
      if (path === '/srv/shot.png') {
        return new HttpResponse(new Uint8Array([137, 80, 78, 71]), { headers: { 'content-type': 'application/octet-stream' } })
      }
      if (path === '/srv/demo.mp4') {
        return new HttpResponse(new Uint8Array([0, 0, 0, 24]), { headers: { 'content-type': 'application/octet-stream' } })
      }
      if (path === '/srv/report.html') {
        return new HttpResponse('<h1>Interactive Report</h1><script>1+1</script>', {
          headers: { 'content-type': 'application/octet-stream' },
        })
      }
      return new HttpResponse('name,score\nalice,99\n', { headers: { 'content-type': 'application/octet-stream' } })
    }),
  )

  render(
    <ConversationView
      items={[
        {
          seq: 1,
          kind: 'reply',
          text: '[shot.png](file:///srv/shot.png) [demo.mp4](file:///srv/demo.mp4) [report.html](file:///srv/report.html) [scores.csv](file:///srv/scores.csv)',
        },
      ]}
      source={{ daemonId: daemon.id, sessionId: 'worker~s1' }}
    />,
    { wrapper: wrapper() },
  )

  // Image zoom
  fireEvent.click(screen.getByRole('button', { name: 'shot.png' }))
  expect(await screen.findByRole('img', { name: 'shot.png' })).toBeTruthy()
  expect(screen.getByTestId('zoom-level').textContent).toBe('100%')
  fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }))
  expect(screen.getByTestId('zoom-level').textContent).toBe('150%')
  fireEvent.doubleClick(screen.getByTestId('zoom-stage'))
  expect(screen.getByTestId('zoom-level').textContent).toBe('100%')
  fireEvent.doubleClick(screen.getByTestId('zoom-stage'))
  expect(screen.getByTestId('zoom-level').textContent).toBe('200%')
  fireEvent.click(screen.getByRole('button', { name: 'Reset zoom' }))
  expect(screen.getByTestId('zoom-level').textContent).toBe('100%')
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))

  // Video playback
  fireEvent.click(screen.getByRole('button', { name: 'demo.mp4' }))
  const video = await screen.findByLabelText('demo.mp4', { selector: 'video' })
  expect(video.hasAttribute('controls')).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))

  // Sandboxed HTML rendering + Source toggle
  fireEvent.click(screen.getByRole('button', { name: 'report.html' }))
  const iframe = await screen.findByTitle('report.html')
  expect(iframe.tagName).toBe('IFRAME')
  expect(iframe.getAttribute('sandbox')).toBe('allow-scripts')
  expect(iframe.getAttribute('srcdoc')).toContain('Interactive Report')
  fireEvent.click(screen.getByRole('button', { name: 'Source' }))
  expect(screen.getByText(/<h1>Interactive Report<\/h1>/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))

  // CSV table rendering
  fireEvent.click(screen.getByRole('button', { name: 'scores.csv' }))
  expect(await screen.findByRole('table')).toBeTruthy()
  expect(screen.getByText('alice')).toBeTruthy()
  expect(screen.getByText('99')).toBeTruthy()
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

it('preserves HTML iframe, zoom, and video DOM state across fullscreen, resize, Source toggle, and focus/reconnect, while refetching on reopen', async () => {
  URL.createObjectURL = vi.fn(() => 'blob:stable-media')
  URL.revokeObjectURL = vi.fn()
  const daemon = addDaemon()
  let htmlRequests = 0
  let svgRequests = 0
  let videoRequests = 0
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/worker~s1/file`, ({ request }) => {
      const path = new URL(request.url).searchParams.get('path')
      if (path === '/srv/slides.html') {
        htmlRequests += 1
        return new HttpResponse(`<h1>Slide Deck v${htmlRequests}</h1>`, {
          headers: { 'content-type': 'application/octet-stream' },
        })
      }
      if (path === '/srv/chart.svg') {
        svgRequests += 1
        return new HttpResponse('<svg xmlns="http://www.w3.org/2000/svg"><circle r="10"/></svg>', {
          headers: { 'content-type': 'application/octet-stream' },
        })
      }
      videoRequests += 1
      return new HttpResponse(new Uint8Array([0, 0, 0, 24]), {
        headers: { 'content-type': 'application/octet-stream' },
      })
    }),
  )

  render(
    <ConversationView
      items={[
        {
          seq: 1,
          kind: 'reply',
          text: '[slides.html](file:///srv/slides.html) [chart.svg](file:///srv/chart.svg) [demo.mp4](file:///srv/demo.mp4)',
        },
      ]}
      source={{ daemonId: daemon.id, sessionId: 'worker~s1' }}
    />,
    { wrapper: wrapper() },
  )

  // Open HTML slides and verify the exact same <iframe> DOM node survives every interaction
  fireEvent.click(screen.getByRole('button', { name: 'slides.html' }))
  const dialog = await screen.findByRole('dialog', { name: 'slides.html' })
  const iframe = await screen.findByTitle('slides.html')
  expect(htmlRequests).toBe(1)

  // Simulate focus returning from iframe / tab switch / network reconnect
  focusManager.setFocused(false)
  focusManager.setFocused(true)
  onlineManager.setOnline(false)
  onlineManager.setOnline(true)
  fireEvent(window, new Event('focus'))
  fireEvent(document, new Event('visibilitychange'))
  fireEvent(window, new Event('online'))
  await Promise.resolve()
  expect(htmlRequests).toBe(1)
  expect(screen.getByTitle('slides.html')).toBe(iframe)

  // Toggle Full screen and back
  fireEvent.click(screen.getByRole('button', { name: 'Full screen' }))
  expect(dialog.getAttribute('data-fullscreen')).toBe('true')
  expect(screen.getByTitle('slides.html')).toBe(iframe)
  fireEvent.click(screen.getByRole('button', { name: 'Exit full screen' }))
  expect(dialog.getAttribute('data-fullscreen')).toBeNull()
  expect(screen.getByTitle('slides.html')).toBe(iframe)

  // Drag resize, verify data-sized + viewport max bounds, and Escape cancels an active drag without closing
  vi.spyOn(dialog, 'getBoundingClientRect').mockReturnValue({
    width: 600,
    height: 480,
    top: 0,
    left: 0,
    right: 600,
    bottom: 480,
    x: 0,
    y: 0,
    toJSON: () => {},
  })
  const se = dialog.querySelector('[data-resize-handle="se"]') as HTMLElement
  fireEvent.pointerDown(se, { pointerId: 1, button: 0, pointerType: 'mouse', clientX: 600, clientY: 480 })
  fireEvent.pointerMove(window, { pointerId: 1, clientX: 660, clientY: 510 })
  fireEvent.pointerUp(window, { pointerId: 1 })
  expect(dialog.getAttribute('data-sized')).toBe('true')
  expect(dialog.style.width).toBe('720px')
  expect(dialog.style.maxWidth).toBe('calc(100vw - 1.5rem)')
  expect(screen.getByTitle('slides.html')).toBe(iframe)

  // Start another drag and cancel with Escape: restores 720px and keeps dialog open
  fireEvent.pointerDown(se, { pointerId: 2, button: 0, pointerType: 'mouse', clientX: 600, clientY: 480 })
  fireEvent.pointerMove(window, { pointerId: 2, clientX: 700, clientY: 560 })
  expect(dialog.style.width).toBe('800px')
  fireEvent.keyDown(window, { key: 'Escape' })
  expect(screen.getByRole('dialog', { name: 'slides.html' })).toBe(dialog)
  expect(dialog.getAttribute('data-resizing')).toBeNull()
  expect(dialog.style.width).toBe('720px')
  expect(screen.getByTitle('slides.html')).toBe(iframe)

  // Window blur during drag cleanly ends resizing state
  fireEvent.pointerDown(se, { pointerId: 3, button: 0, pointerType: 'mouse', clientX: 600, clientY: 480 })
  expect(dialog.getAttribute('data-resizing')).toBe('true')
  fireEvent(window, new Event('blur'))
  expect(dialog.getAttribute('data-resizing')).toBeNull()

  // Toggle Source -> Preview keeps the exact same <iframe> mounted
  fireEvent.click(screen.getByRole('button', { name: 'Source' }))
  expect(screen.getByText(/Slide Deck v1/)).toBeTruthy()
  expect(screen.getByTitle('slides.html')).toBe(iframe)
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  expect(screen.getByTitle('slides.html')).toBe(iframe)
  expect(htmlRequests).toBe(1)

  // Closing and reopening fetches fresh disk content
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  fireEvent.click(screen.getByRole('button', { name: 'slides.html' }))
  const reopened = await screen.findByTitle('slides.html')
  expect(htmlRequests).toBe(2)
  expect(reopened.getAttribute('srcdoc')).toContain('Slide Deck v2')
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))

  // SVG keeps zoom level across fullscreen, focus, and Source -> Preview toggle
  fireEvent.click(screen.getByRole('button', { name: 'chart.svg' }))
  expect(await screen.findByRole('img', { name: 'chart.svg' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }))
  expect(screen.getByTestId('zoom-level').textContent).toBe('150%')
  fireEvent.click(screen.getByRole('button', { name: 'Full screen' }))
  focusManager.setFocused(false)
  focusManager.setFocused(true)
  fireEvent.click(screen.getByRole('button', { name: 'Source' }))
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
  expect(screen.getByTestId('zoom-level').textContent).toBe('150%')
  expect(svgRequests).toBe(1)
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))

  // Video keeps exact same <video> DOM node across fullscreen and window focus
  fireEvent.click(screen.getByRole('button', { name: 'demo.mp4' }))
  const video = await screen.findByLabelText('demo.mp4', { selector: 'video' })
  fireEvent.click(screen.getByRole('button', { name: 'Full screen' }))
  focusManager.setFocused(false)
  focusManager.setFocused(true)
  fireEvent.click(screen.getByRole('button', { name: 'Exit full screen' }))
  expect(screen.getByLabelText('demo.mp4', { selector: 'video' })).toBe(video)
  expect(videoRequests).toBe(1)
})

it('opens in a resizable right sidebar on wide screens and toggles cleanly between sidebar and window mode', async () => {
  const originalMatchMedia = window.matchMedia
  window.matchMedia = vi.fn((query: string) => ({
    matches: query === '(min-width: 48rem)',
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })) as typeof window.matchMedia

  try {
    const daemon = addDaemon()
    let mdRequests = 0
    let htmlRequests = 0
    server.use(
      http.get(`${DAEMON_URL}/v1/sessions/worker~s1/file`, ({ request }) => {
        const path = new URL(request.url).searchParams.get('path')
        if (path === '/srv/plan.md') {
          mdRequests += 1
          return new HttpResponse('# Side-by-side Plan\n\nRead while replying.\n', {
            headers: { 'content-type': 'application/octet-stream' },
          })
        }
        htmlRequests += 1
        return new HttpResponse('<h1>Deck</h1>', { headers: { 'content-type': 'application/octet-stream' } })
      }),
    )

    render(
      <ConversationView
        items={[{ seq: 1, kind: 'reply', text: 'Check [plan.md](file:///srv/plan.md) and [slides.html](file:///srv/slides.html).' }]}
        source={{ daemonId: daemon.id, sessionId: 'worker~s1' }}
      />,
      { wrapper: wrapper() },
    )

    // Opens docked in right sidebar by default on wide screens (no modal dialog)
    fireEvent.click(screen.getByRole('button', { name: 'plan.md' }))
    const pane = await screen.findByRole('complementary', { name: 'plan.md' })
    expect(pane.getAttribute('data-component')).toBe('file-preview-pane')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(await screen.findByText('Side-by-side Plan')).toBeTruthy()
    expect(mdRequests).toBe(1)

    // Drag left edge to widen the right sidebar, and verify Escape cancels an active drag
    vi.spyOn(pane, 'getBoundingClientRect').mockReturnValue({
      width: 500,
      height: 700,
      top: 0,
      left: 500,
      right: 1000,
      bottom: 700,
      x: 500,
      y: 0,
      toJSON: () => {},
    })
    const handle = pane.querySelector('[data-pane-resize="left"]') as HTMLElement
    expect(handle).toBeTruthy()
    fireEvent.pointerDown(handle, { pointerId: 1, button: 0, pointerType: 'mouse', clientX: 500, clientY: 200 })
    fireEvent.pointerMove(window, { pointerId: 1, clientX: 400, clientY: 200 })
    fireEvent.pointerUp(window, { pointerId: 1 })
    expect(pane.style.width).toBe('600px')

    fireEvent.pointerDown(handle, { pointerId: 2, button: 0, pointerType: 'mouse', clientX: 400, clientY: 200 })
    fireEvent.pointerMove(window, { pointerId: 2, clientX: 350, clientY: 200 })
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(pane.style.width).toBe('600px')

    // Switch to another file while docked: keeps width and preserves iframe across pane resize
    fireEvent.click(screen.getByRole('button', { name: 'slides.html' }))
    const htmlPane = await screen.findByRole('complementary', { name: 'slides.html' })
    const iframe = await screen.findByTitle('slides.html')
    expect(htmlPane.style.width).toBe('600px')
    expect(htmlRequests).toBe(1)
    const htmlHandle = htmlPane.querySelector('[data-pane-resize="left"]') as HTMLElement
    fireEvent.doubleClick(htmlHandle)
    expect(htmlPane.style.width).toBe('')
    expect(screen.getByTitle('slides.html')).toBe(iframe)

    // Toggle Source, then pop out to Window mode: zero extra fetch and preserves Source state
    fireEvent.click(screen.getByRole('button', { name: 'Source' }))
    expect(screen.getByText('<h1>Deck</h1>')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Open in window' }))
    expect(screen.queryByRole('complementary', { name: 'slides.html' })).toBeNull()
    const dialog = await screen.findByRole('dialog', { name: 'slides.html' })
    expect(dialog).toBeTruthy()
    expect(screen.getByText('<h1>Deck</h1>')).toBeTruthy()
    expect(htmlRequests).toBe(1)

    // Dock back to right sidebar without refetching
    fireEvent.click(screen.getByRole('button', { name: 'Dock to side' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(await screen.findByRole('complementary', { name: 'slides.html' })).toBeTruthy()
    expect(htmlRequests).toBe(1)

    // Close and reopen: opens in right sidebar by default again
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('complementary', { name: 'slides.html' })).toBeNull()
  } finally {
    window.matchMedia = originalMatchMedia
  }
})

it('preserves each session’s open file preview, mode, width, Source toggle, and scroll position across session switches without refetching', async () => {
  const originalMatchMedia = window.matchMedia
  window.matchMedia = vi.fn((query: string) => ({
    matches: query === '(min-width: 48rem)',
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })) as typeof window.matchMedia

  try {
    const daemon = addDaemon()
    let s1Requests = 0
    server.use(
      http.get(`${DAEMON_URL}/v1/sessions/worker~s1/file`, () => {
        s1Requests += 1
        return new HttpResponse(`# Plan v${s1Requests}\n\nParagraph content for session one.\n`, {
          headers: { 'content-type': 'application/octet-stream' },
        })
      }),
    )

    const Wrapper = wrapper()
    const view1 = render(
      <Wrapper>
        <ConversationView
          key="s1"
          items={[{ seq: 1, kind: 'reply', text: 'See [plan.md](file:///srv/plan.md).' }]}
          source={{ daemonId: daemon.id, sessionId: 'worker~s1' }}
        />
      </Wrapper>,
    )

    // Open plan.md in right sidebar, resize it, toggle Source, and scroll it down.
    fireEvent.click(screen.getByRole('button', { name: 'plan.md' }))
    const pane1 = await screen.findByRole('complementary', { name: 'plan.md' })
    expect(await screen.findByText('Plan v1')).toBeTruthy()
    expect(s1Requests).toBe(1)

    vi.spyOn(pane1, 'getBoundingClientRect').mockReturnValue({
      width: 500,
      height: 700,
      top: 0,
      left: 500,
      right: 1000,
      bottom: 700,
      x: 500,
      y: 0,
      toJSON: () => {},
    })
    const handle = pane1.querySelector('[data-pane-resize="left"]') as HTMLElement
    fireEvent.pointerDown(handle, { pointerId: 1, button: 0, pointerType: 'mouse', clientX: 500, clientY: 200 })
    fireEvent.pointerMove(window, { pointerId: 1, clientX: 380, clientY: 200 })
    fireEvent.pointerUp(window, { pointerId: 1 })
    expect(pane1.style.width).toBe('620px')

    fireEvent.click(screen.getByRole('button', { name: 'Source' }))
    expect(screen.getByText(/# Plan v1/)).toBeTruthy()

    const scroller1 = pane1.lastElementChild as HTMLElement
    scroller1.scrollTop = 240
    fireEvent.scroll(scroller1)

    // Switch to session 2: session 2 has no preview open.
    view1.rerender(
      <Wrapper>
        <ConversationView
          key="s2"
          items={[{ seq: 1, kind: 'reply', text: 'Second session.' }]}
          source={{ daemonId: daemon.id, sessionId: 'worker~s2' }}
        />
      </Wrapper>,
    )
    expect(screen.queryByRole('complementary', { name: 'plan.md' })).toBeNull()

    // Switch back to session 1: right sidebar, custom width, Source mode, scroll position, and content all stay intact with zero refetch!
    view1.rerender(
      <Wrapper>
        <ConversationView
          key="s1"
          items={[{ seq: 1, kind: 'reply', text: 'See [plan.md](file:///srv/plan.md).' }]}
          source={{ daemonId: daemon.id, sessionId: 'worker~s1' }}
        />
      </Wrapper>,
    )
    const restoredPane = await screen.findByRole('complementary', { name: 'plan.md' })
    expect(restoredPane.style.width).toBe('620px')
    expect(screen.getByText(/# Plan v1/)).toBeTruthy()
    expect((restoredPane.lastElementChild as HTMLElement).scrollTop).toBe(240)
    expect(s1Requests).toBe(1)

    // Explicitly closing and reopening fetches fresh content (v2) and resets Source/scroll.
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    fireEvent.click(screen.getByRole('button', { name: 'plan.md' }))
    expect(await screen.findByText('Plan v2')).toBeTruthy()
    expect(s1Requests).toBe(2)
  } finally {
    window.matchMedia = originalMatchMedia
  }
})

it('jumps to line ranges (#L5-L42, doc.md:5-42) and section anchors (#3.2) in an already-open or newly opened Markdown file without refetching', async () => {
  const originalMatchMedia = window.matchMedia
  window.matchMedia = vi.fn((query: string) => ({
    matches: query === '(min-width: 48rem)',
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })) as typeof window.matchMedia

  try {
    const daemon = addDaemon()
    let requests = 0
    const doc = [
      '# Proposal',
      '',
      'Intro paragraph.',
      '',
      '## 1. Core Paradigm',
      'Motivation details on line 6.',
      '',
      '### 3.2 离线 Patch-Delta 索引与原子微集合',
      'Patch-Delta body with [back to top](#proposal).',
    ].join('\n')

    server.use(
      http.get(`${DAEMON_URL}/v1/sessions/worker~s1/file`, ({ request }) => {
        const path = new URL(request.url).searchParams.get('path')
        expect(path).toBe('/srv/proposal.md')
        requests += 1
        return new HttpResponse(doc, { headers: { 'content-type': 'application/octet-stream' } })
      }),
    )

    render(
      <ConversationView
        items={[
          {
            seq: 1,
            kind: 'reply',
            text: '核心范式（[L5-L6](file:///srv/proposal.md#L5-L6)），索引（[3.2 节](file:///srv/proposal.md#3.2)），以及（[行号链接](/srv/proposal.md:5-6)）。',
          },
        ]}
        source={{ daemonId: daemon.id, sessionId: 'worker~s1' }}
      />,
      { wrapper: wrapper() },
    )

    // Clicking #L5-L6 opens the file and highlights the target heading/paragraph
    fireEvent.click(screen.getByRole('button', { name: 'L5-L6' }))
    const pane = await screen.findByRole('complementary', { name: 'proposal.md' })
    const coreHeading = await screen.findByText('1. Core Paradigm')
    expect(coreHeading.dataset.previewHighlight).toBe('true')
    expect(requests).toBe(1)

    // Clicking a section anchor on the SAME already-open file jumps & highlights WITHOUT refetching
    fireEvent.click(screen.getByRole('button', { name: '3.2 节' }))
    const secHeading = screen.getByText('3.2 离线 Patch-Delta 索引与原子微集合')
    expect(secHeading.dataset.previewHighlight).toBe('true')
    expect(coreHeading.dataset.previewHighlight).toBeUndefined()
    expect(requests).toBe(1)

    // Clicking a colon-style line link (/srv/proposal.md:5-6) also jumps back without refetching
    fireEvent.click(screen.getByRole('button', { name: '行号链接' }))
    expect(coreHeading.dataset.previewHighlight).toBe('true')
    expect(requests).toBe(1)

    // Clicking an internal #anchor link inside the rendered Markdown preview jumps within the pane
    fireEvent.click(screen.getByRole('link', { name: 'back to top' }))
    const topHeading = screen.getByText('Proposal')
    expect(topHeading.dataset.previewHighlight).toBe('true')
    expect(pane.contains(topHeading)).toBe(true)
    expect(requests).toBe(1)
  } finally {
    window.matchMedia = originalMatchMedia
  }
})

it('shows a download page for files over 25 MB and downloads them via download=true with retry on failure', async () => {
  const createdBlobs: Blob[] = []
  URL.createObjectURL = vi.fn((blob: Blob) => {
    createdBlobs.push(blob)
    return 'blob:large-download'
  })
  URL.revokeObjectURL = vi.fn()
  const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const daemon = addDaemon()
  let downloadAttempts = 0

  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/worker~s1/file`, ({ request }) => {
      const url = new URL(request.url)
      const path = url.searchParams.get('path')
      const download = url.searchParams.get('download') === 'true'
      if (path === '/srv/promo.mp4') {
        if (!download) {
          return HttpResponse.json({ detail: 'larger than 25 MB', size: 48_000_000, max_bytes: 25 * 1024 * 1024 }, { status: 413 })
        }
        downloadAttempts += 1
        if (downloadAttempts === 1) {
          return HttpResponse.json({ detail: 'worker is offline' }, { status: 409 })
        }
        return new HttpResponse(new Uint8Array([1, 2, 3, 4]), {
          headers: {
            'content-type': 'application/octet-stream',
            'content-length': '4',
          },
        })
      }
      return HttpResponse.json({ detail: 'larger than 25 MB' }, { status: 413 })
    }),
  )

  render(
    <ConversationView
      items={[
        {
          seq: 1,
          kind: 'reply',
          text: 'Rendered [promo.mp4](file:///srv/promo.mp4) and [legacy.bin](file:///srv/legacy.bin).',
        },
      ]}
      source={{ daemonId: daemon.id, sessionId: 'worker~s1' }}
    />,
    { wrapper: wrapper() },
  )

  // File > 25 MB with size metadata shows the download page instead of an error dead-end
  fireEvent.click(screen.getByRole('button', { name: 'promo.mp4' }))
  const dialog = await screen.findByRole('dialog', { name: 'promo.mp4' })
  expect(await screen.findByText(/too large to preview inline \(over 25 MB\)/i)).toBeTruthy()
  expect(dialog.textContent).toContain('/srv/promo.mp4 · 48 MB')
  expect(screen.getByRole('group', { name: 'promo.mp4' }).textContent).toContain('48 MB')

  // First download fails (node offline) -> shows error and Retry button
  fireEvent.click(screen.getByRole('button', { name: 'Download' }))
  expect(await screen.findByText('worker is offline')).toBeTruthy()
  expect(clickSpy).not.toHaveBeenCalled()

  // Retry succeeds -> downloads via download=true and saves blob
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await vi.waitFor(() => {
    expect(clickSpy).toHaveBeenCalledTimes(1)
  })
  expect(downloadAttempts).toBe(2)
  expect(createdBlobs.length).toBe(1)
  expect(await createdBlobs[0]!.arrayBuffer()).toEqual(new Uint8Array([1, 2, 3, 4]).buffer)
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))

  // Older daemon returning 413 without size metadata still shows the download page
  fireEvent.click(screen.getByRole('button', { name: 'legacy.bin' }))
  expect(await screen.findByText('Over 25 MB')).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Download' })).toBeTruthy()

  clickSpy.mockRestore()
})
