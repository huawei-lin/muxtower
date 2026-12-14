import { Outlet, RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter, redirect } from '@tanstack/react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { daemonKey } from '@/lib/query'
import { beforeEach, describe, expect, it } from 'vitest'
import { escapeTakenElsewhere, useCloseSettings, useEscapeCloses, useSettingsReturn, useWatchSettingsReturn } from './return-to'

function Shell() {
  useWatchSettingsReturn()
  return <Outlet />
}

/** A Settings page in small: its ✕, Escape, and (`window.__confirm`) a real dialog open over it. */
function Close() {
  const close = useCloseSettings()
  useEscapeCloses(close)
  const [confirm, setConfirm] = useState(() => window.__confirm === true)
  return (
    <>
      <button type="button" onClick={close}>
        Close settings
      </button>
      <Dialog open={confirm} onOpenChange={setConfirm}>
        <DialogContent title="Forget this device?">
          <p>It will need pairing again.</p>
        </DialogContent>
      </Dialog>
    </>
  )
}

declare global {
  interface Window {
    __confirm?: boolean
  }
}

/** The app's shape in small: the list, a session, Settings with a category and a page, and `/daemons` redirecting in. */
async function app(path: string, queries = new QueryClient()) {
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
  render(
    <QueryClientProvider client={queries}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  await act(() => router.load())
  const go = (href: string) => act(() => router.navigate({ href }))
  const close = async () => {
    fireEvent.click(await screen.findByRole('button', { name: 'Close settings' }))
    await act(() => new Promise((r) => setTimeout(r, 0)))
  }
  return { router, go, close, at: () => router.state.location.href }
}

beforeEach(() => {
  useSettingsReturn.setState({ href: null })
  window.__confirm = false
})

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

  it('goes to the list when that session is gone from its hub’s list; a hub not known here keeps the place', async () => {
    const queries = new QueryClient()
    queries.setQueryData(daemonKey('d1', 'sessions'), [{ id: 's2' }])
    const { go, close, at } = await app('/d/d1/s/s1', queries)
    await go('/settings/voice')
    await close()
    expect(at()).toBe('/')
    await go('/d/d1/s/s2')
    await go('/settings/voice')
    await close()
    expect(at()).toBe('/d/d1/s/s2')
    await go('/d/d9/s/s1') // its hub's sessions never fetched here
    await go('/settings')
    await close()
    expect(at()).toBe('/d/d9/s/s1')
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
  it('closes Settings back to where it was entered from', async () => {
    const { go, at } = await app('/d/d1/s/s1')
    await go('/settings/voice')
    fireEvent.keyDown(document.body, { key: 'Escape' })
    await act(() => new Promise((r) => setTimeout(r, 0)))
    expect(at()).toBe('/d/d1/s/s1')
  })

  it('with a dialog open over Settings, closes the dialog only: Settings stays', async () => {
    window.__confirm = true
    const { go, at } = await app('/d/d1/s/s1')
    await go('/settings/voice')
    const dialog = await screen.findByRole('dialog', { name: 'Forget this device?' })
    fireEvent.keyDown(dialog, { key: 'Escape' })
    await act(() => new Promise((r) => setTimeout(r, 0)))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(at()).toBe('/settings/voice')
    fireEvent.keyDown(document.body, { key: 'Escape' }) // the next one is Settings'
    await act(() => new Promise((r) => setTimeout(r, 0)))
    expect(at()).toBe('/d/d1/s/s1')
  })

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
