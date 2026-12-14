import { Outlet, RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter, redirect } from '@tanstack/react-router'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import { escapeTakenElsewhere, useCloseSettings, useSettingsReturn, useWatchSettingsReturn } from './return-to'

function Shell() {
  useWatchSettingsReturn()
  return <Outlet />
}

function Close() {
  const close = useCloseSettings()
  return (
    <button type="button" onClick={close}>
      Close settings
    </button>
  )
}

/** The app's shape in small: the list, a session, Settings with a category and a page, and `/daemons` redirecting in. */
async function app(path: string) {
  const root = createRootRoute({ component: Shell })
  const page = (p: string, ui: () => React.ReactNode = () => null) => createRoute({ getParentRoute: () => root, path: p, component: ui })
  const daemons = createRoute({
    getParentRoute: () => root,
    path: '/daemons',
    beforeLoad: () => {
      throw redirect({ to: '/settings/$category', params: { category: 'machines' }, replace: true })
    },
  })
  const routeTree = root.addChildren([
    page('/'),
    page('/d/$daemonId/s/$sessionId'),
    page('/settings', Close),
    page('/settings/$category', Close),
    page('/settings/$category/$page', Close),
    daemons,
  ])
  const router = createRouter({ routeTree, history: createMemoryHistory({ initialEntries: [path] }) })
  render(<RouterProvider router={router} />)
  await act(() => router.load())
  const go = (href: string) => act(() => router.navigate({ href }))
  const close = async () => {
    fireEvent.click(await screen.findByRole('button', { name: 'Close settings' }))
    await act(() => new Promise((r) => setTimeout(r, 0)))
  }
  return { router, go, close, at: () => router.state.location.href }
}

beforeEach(() => useSettingsReturn.setState({ href: null }))

describe('closing Settings', () => {
  it('goes back to the session it was entered from, its search kept, however deep Settings went', async () => {
    const { go, close, at } = await app('/d/d1/s/s1?q=x')
    await go('/settings')
    await go('/settings/voice')
    await go('/settings/voice/dictionary')
    await close()
    expect(at()).toBe('/d/d1/s/s1?q=x')
  })

  it('keeps the place through Back within Settings', async () => {
    const { router, go, close, at } = await app('/d/d1/s/s1')
    await go('/settings/voice')
    await go('/settings/voice/dictionary')
    await act(async () => {
      router.history.back()
      await new Promise((r) => setTimeout(r, 0))
    })
    expect(at()).toBe('/settings/voice')
    await close()
    expect(at()).toBe('/d/d1/s/s1')
  })

  it('counts a /daemons link from where it was followed, not the redirect', async () => {
    const { go, close, at } = await app('/d/d1/s/s2')
    await go('/daemons')
    expect(at()).toBe('/settings/machines')
    await close()
    expect(at()).toBe('/d/d1/s/s2')
  })

  it('opened directly: the session list', async () => {
    const { close, at } = await app('/settings/voice/dictionary')
    await close()
    expect(at()).toBe('/')
  })

  it('a later visit to Settings counts from its own place', async () => {
    const { go, close, at } = await app('/d/d1/s/s1')
    await go('/settings')
    await go('/d/d1/s/s3')
    await go('/settings/voice')
    await close()
    expect(at()).toBe('/d/d1/s/s3')
  })
})

describe('Escape', () => {
  const key = (target: Element) => {
    let seen: KeyboardEvent | null = null
    const listen = (e: KeyboardEvent) => void (seen = e)
    window.addEventListener('keydown', listen)
    fireEvent.keyDown(target, { key: 'Escape' })
    window.removeEventListener('keydown', listen)
    return seen!
  }

  it('is Settings’ own on the page, not in a field, a dialog or a menu', () => {
    document.body.innerHTML = '<main><p>Voice</p><input aria-label="Search settings" /></main>'
    expect(escapeTakenElsewhere(key(document.querySelector('p')!))).toBe(false)
    expect(escapeTakenElsewhere(key(document.querySelector('input')!))).toBe(true) // the search box clears itself
    document.body.insertAdjacentHTML('beforeend', '<div role="dialog"><p>Sure?</p></div>')
    expect(escapeTakenElsewhere(key(document.querySelector('main p')!))).toBe(true)
    document.body.innerHTML = '<main><p>Voice</p></main><div role="menu"></div>'
    expect(escapeTakenElsewhere(key(document.querySelector('p')!))).toBe(true)
  })
})
