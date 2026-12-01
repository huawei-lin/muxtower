import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useLayoutDrawer } from '@/lib/layout-drawer'
import { ShowSidebarOver } from './-panes'

vi.mock('@/features/daemons/hooks/use-daemons-need-a-look', () => ({ useDaemonsNeedALook: () => null }))

afterEach(() => useLayoutDrawer.setState({ open: false, sidebarOpen: false }))

// On a phone, the list's drawer's panel-left: the sidebar, one level further left.
it('opens the sidebar over the list’s drawer, says so, and takes the focus back when it closes', () => {
  act(() => useLayoutDrawer.getState().setOpen(true))
  render(<ShowSidebarOver />)
  const button = screen.getByRole('button', { name: 'Show the sidebar' })
  expect(button).toHaveAttribute('aria-expanded', 'false')
  button.focus()
  fireEvent.click(button)
  expect(useLayoutDrawer.getState()).toMatchObject({ open: true, sidebarOpen: true })
  expect(button).toHaveAttribute('aria-expanded', 'true')
  button.blur() // the list's drawer went inert under the sidebar: the focus was lost
  act(() => useLayoutDrawer.getState().setSidebarOpen(false))
  expect(button).toHaveFocus()
  expect(useLayoutDrawer.getState().open).toBe(true) // one level only
})
