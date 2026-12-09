import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import { checkRenderer, resetDiagnostics } from '@/lib/diagnostics'
import { useDaemonsPagePrefs } from '../store'
import { Diagnostics } from './diagnostics'

beforeEach(() => {
  resetDiagnostics()
  localStorage.clear()
  useDaemonsPagePrefs.setState({ diagnosticsOpen: false })
})

async function renderAt(path = '/daemons') {
  const root = createRootRoute({
    component: () => <Diagnostics extra={<p>the push log</p>} extraAnchor="push-log" />,
  })
  const router = createRouter({ routeTree: root, history: createMemoryHistory({ initialEntries: [path] }) })
  await act(async () => {
    render(<RouterProvider router={router} />)
  })
  return screen.getByRole('button', { name: 'Diagnostics' })
}

it('is folded by default, its heading a toggle that controls it', async () => {
  const toggle = await renderAt()
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(document.getElementById(toggle.getAttribute('aria-controls')!)).not.toBeNull()
  expect(screen.queryByText('Live updates')).toBeNull()
  expect(screen.queryByText('the push log')).toBeNull()

  fireEvent.click(toggle)
  expect(toggle).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByText('Live updates')).toBeInTheDocument()
  expect(screen.getByText('the push log')).toBeInTheDocument()
})

it('is a native button, focusable (Enter and Space: e2e/diagnostics.spec.ts)', async () => {
  const toggle = await renderAt()
  expect(toggle.tagName).toBe('BUTTON')
  expect(toggle).toHaveAttribute('type', 'button')
  toggle.focus()
  expect(toggle).toHaveFocus()
})

it('remembers open or folded on this device', async () => {
  fireEvent.click(await renderAt())
  expect(JSON.parse(localStorage.getItem('muxtower.daemons-page')!).state.diagnosticsOpen).toBe(true)
  await act(() => useDaemonsPagePrefs.persist.rehydrate())
  expect(useDaemonsPagePrefs.getState().diagnosticsOpen).toBe(true)
})

it('opens as it was left', async () => {
  useDaemonsPagePrefs.setState({ diagnosticsOpen: true })
  expect(await renderAt()).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByText('Live updates')).toBeInTheDocument()
})

it('says what is over a limit beside the heading while folded, and in full once open', async () => {
  checkRenderer('Google SwiftShader')
  const toggle = await renderAt()
  const headingRow = screen.getByRole('heading', { name: 'Diagnostics' }).parentElement!
  expect(headingRow).toHaveTextContent(/^Diagnostics.*browser lost GPU acceleration/)
  fireEvent.click(toggle)
  // Once open, said among the rest, no longer beside the heading.
  expect(headingRow).toHaveTextContent(/^Diagnostics$/)
  expect(screen.getAllByText(/browser lost GPU acceleration/).length).toBeGreaterThan(0)
})

it('shows nothing beside the heading while all is well', async () => {
  await renderAt()
  expect(screen.getByRole('region', { name: 'Diagnostics' })).toHaveTextContent(/^Diagnostics$/)
})

it.each(['diagnostics', 'push-log'])('opens for a link to #%s, and lands there', async (hash) => {
  const scrolled: string[] = []
  const was = Element.prototype.scrollIntoView
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolled.push(this.id)
  }
  try {
    const toggle = await renderAt(`/daemons#${hash}`)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('the push log')).toBeInTheDocument()
    expect(scrolled).toContain(hash)
  } finally {
    Element.prototype.scrollIntoView = was
  }
})
