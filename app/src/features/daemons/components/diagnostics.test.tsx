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

async function renderAt(path = '/settings/advanced') {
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
  expect(screen.getByText('the push log')).toBeInTheDocument()
})

it('says first in plain words whether all is well; the numbers are under Details, folded', async () => {
  fireEvent.click(await renderAt())
  expect(screen.getByText(/runs smoothly on this device/)).toBeInTheDocument()
  const details = screen.getByRole('button', { name: 'Diagnostics details' })
  expect(details).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByText('Live updates')).toBeNull()
  fireEvent.click(details)
  expect(details).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByText('Live updates')).toBeInTheDocument()
  expect(screen.getByText('JS heap')).toBeInTheDocument()
})

it('is a native button, focusable (the browser gives it Enter and Space)', async () => {
  const toggle = await renderAt()
  expect(toggle.tagName).toBe('BUTTON')
  expect(toggle).toHaveAttribute('type', 'button')
  toggle.focus()
  expect(toggle).toHaveFocus()
})

it('remembers open or folded on this device', async () => {
  const toggle = await renderAt()
  fireEvent.click(toggle)
  expect(JSON.parse(localStorage.getItem('muxtower.daemons-page')!).state.diagnosticsOpen).toBe(true)
  await act(() => useDaemonsPagePrefs.persist.rehydrate())
  expect(useDaemonsPagePrefs.getState().diagnosticsOpen).toBe(true)
  fireEvent.click(toggle) // folded again: kept folded
  expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(screen.queryByRole('button', { name: 'Diagnostics details' })).toBeNull()
  expect(JSON.parse(localStorage.getItem('muxtower.daemons-page')!).state.diagnosticsOpen).toBe(false)
})

it('opens as it was left', async () => {
  useDaemonsPagePrefs.setState({ diagnosticsOpen: true })
  expect(await renderAt()).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByText('the push log')).toBeInTheDocument()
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
  expect(screen.queryByText(/runs smoothly/)).toBeNull()
})

it('says beside the heading what the section below says is wrong (the push log)', async () => {
  const root = createRootRoute({
    component: () => <Diagnostics extra={<p>log</p>} extraAlerts={['2 notifications could not be cleared']} />,
  })
  const router = createRouter({ routeTree: root, history: createMemoryHistory({ initialEntries: ['/daemons'] }) })
  await act(async () => {
    render(<RouterProvider router={router} />)
  })
  const headingRow = screen.getByRole('heading', { name: 'Diagnostics' }).parentElement!
  expect(headingRow).toHaveTextContent(/^Diagnostics2 notifications could not be cleared$/)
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
    const toggle = await renderAt(`/settings/advanced#${hash}`)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('the push log')).toBeInTheDocument()
    expect(scrolled).toContain(hash)
  } finally {
    Element.prototype.scrollIntoView = was
  }
})
