import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  LIST_WIDTH_MAX,
  LIST_WIDTH_MIN,
  SIDEBAR_WIDTH_MAX,
  SIDEBAR_WIDTH_MIN,
  SIDE_CHAT_WIDTH_MAX,
  SIDE_CHAT_WIDTH_MIN,
  clampPaneWidth,
  layoutsFor,
  listDrawerWidthCss,
  listHeaderCompact,
  listWidthCss,
  migrateLayout,
  shownLayout,
  sideChatOverlayWidthCss,
  sideChatWidthCss,
  sidebarDrawerWidthCss,
  sidebarWidthCss,
  useFullScreen,
  useLayoutPrefs,
  useLayoutShortcut,
  type Layout,
} from './layout-prefs'

afterEach(() => useLayoutPrefs.setState({ layout: 'full', previous: 'full', sidebarWidth: null, listWidth: null, sideChatWidth: null }))

const press = (init: KeyboardEventInit) => window.dispatchEvent(new KeyboardEvent('keydown', { cancelable: true, ...init }))

describe('the saved layout', () => {
  it('version 1 (the sidebar and the list shown or not) becomes the layout each pair was', () => {
    const cases: [{ sidebar: boolean; list: boolean }, Layout][] = [
      [{ sidebar: true, list: true }, 'full'],
      [{ sidebar: false, list: true }, 'list'],
      [{ sidebar: false, list: false }, 'session'],
      [{ sidebar: true, list: false }, 'full'],
    ]
    for (const [old, layout] of cases) expect(migrateLayout(old, 1)).toEqual({ layout, previous: 'full' })
  })

  it('a version 1 value of the wrong shape counts as shown', () => {
    expect(migrateLayout({ sidebar: 'no', list: false }, 1)).toEqual({ layout: 'full', previous: 'full' })
    expect(migrateLayout({ sidebar: false }, 1)).toEqual({ layout: 'list', previous: 'full' })
  })

  it('loads from version 1 in localStorage, and drops a layout it does not know', async () => {
    localStorage.setItem('muxtower.layout', JSON.stringify({ state: { sidebar: false, list: false }, version: 1 }))
    await useLayoutPrefs.persist.rehydrate()
    expect(useLayoutPrefs.getState()).toMatchObject({ layout: 'session', previous: 'full', sidebarWidth: null, listWidth: null })
    localStorage.setItem('muxtower.layout', JSON.stringify({ state: { layout: 'wide', previous: 3 }, version: 2 }))
    await useLayoutPrefs.persist.rehydrate()
    expect(useLayoutPrefs.getState()).toMatchObject({ layout: 'full', previous: 'full', sidebarWidth: null, listWidth: null })
    localStorage.clear()
  })

  it('clamps, persists, resets, and validates saved sidebar and list widths', async () => {
    expect(clampPaneWidth(100, SIDEBAR_WIDTH_MIN, SIDEBAR_WIDTH_MAX)).toBe(SIDEBAR_WIDTH_MIN)
    expect(clampPaneWidth(999, SIDEBAR_WIDTH_MIN, SIDEBAR_WIDTH_MAX)).toBe(SIDEBAR_WIDTH_MAX)
    expect(clampPaneWidth(275.6, SIDEBAR_WIDTH_MIN, SIDEBAR_WIDTH_MAX)).toBe(276)
    expect(sidebarWidthCss(300)).toContain('300px')
    expect(sidebarDrawerWidthCss(300)).toContain('88vw')
    expect(listWidthCss(400)).toContain('400px')
    expect(listDrawerWidthCss(400)).toContain('92vw')
    expect(sideChatWidthCss(480)).toContain('480px')
    expect(sideChatOverlayWidthCss(480)).toContain('96vw')

    useLayoutPrefs.getState().setSidebarWidth(999)
    expect(useLayoutPrefs.getState().sidebarWidth).toBe(SIDEBAR_WIDTH_MAX)
    useLayoutPrefs.getState().setSidebarWidth(50)
    expect(useLayoutPrefs.getState().sidebarWidth).toBe(SIDEBAR_WIDTH_MIN)
    useLayoutPrefs.getState().setSidebarWidth(null)
    expect(useLayoutPrefs.getState().sidebarWidth).toBeNull()

    useLayoutPrefs.getState().setListWidth(999)
    expect(useLayoutPrefs.getState().listWidth).toBe(LIST_WIDTH_MAX)
    useLayoutPrefs.getState().setListWidth(50)
    expect(useLayoutPrefs.getState().listWidth).toBe(LIST_WIDTH_MIN)
    useLayoutPrefs.getState().setListWidth(null)
    expect(useLayoutPrefs.getState().listWidth).toBeNull()

    useLayoutPrefs.getState().setSideChatWidth(999)
    expect(useLayoutPrefs.getState().sideChatWidth).toBe(SIDE_CHAT_WIDTH_MAX)
    useLayoutPrefs.getState().setSideChatWidth(50)
    expect(useLayoutPrefs.getState().sideChatWidth).toBe(SIDE_CHAT_WIDTH_MIN)
    useLayoutPrefs.getState().setSideChatWidth(null)
    expect(useLayoutPrefs.getState().sideChatWidth).toBeNull()

    localStorage.setItem(
      'muxtower.layout',
      JSON.stringify({ state: { layout: 'full', previous: 'full', sidebarWidth: 310, listWidth: 420, sideChatWidth: 500 }, version: 2 }),
    )
    await useLayoutPrefs.persist.rehydrate()
    expect(useLayoutPrefs.getState()).toMatchObject({ sidebarWidth: 310, listWidth: 420, sideChatWidth: 500 })

    localStorage.setItem(
      'muxtower.layout',
      JSON.stringify({
        state: { layout: 'full', previous: 'full', sidebarWidth: 'wide', listWidth: Number.NaN, sideChatWidth: 'big' },
        version: 2,
      }),
    )
    await useLayoutPrefs.persist.rehydrate()
    expect(useLayoutPrefs.getState()).toMatchObject({ sidebarWidth: null, listWidth: null, sideChatWidth: null })
    localStorage.clear()
  })
})

describe('a narrow screen', () => {
  it('shows the widest layout it can, and never writes it back', () => {
    const fold = { dock: false, split: true }
    expect(shownLayout('full', fold)).toBe('list')
    expect(shownLayout('list', fold)).toBe('list')
    expect(shownLayout('session', fold)).toBe('session')
    expect(shownLayout('full', { dock: false, split: false })).toBeNull() // a phone: one pane at a time
    expect(useLayoutPrefs.getState().layout).toBe('full') // still what was picked: unfolded, it is back
    expect(shownLayout(useLayoutPrefs.getState().layout, { dock: true, split: true })).toBe('full')
  })

  it('offers the layouts it can show: three, two, none', () => {
    expect(layoutsFor({ dock: true, split: true })).toEqual(['full', 'list', 'session'])
    expect(layoutsFor({ dock: false, split: true })).toEqual(['list', 'session'])
    expect(layoutsFor({ dock: false, split: false })).toEqual([])
  })

  it('folds list header links and layout switch only when the pane narrows below each mode threshold', () => {
    // Docked sidebar: the list header has neither HeaderLinks nor PanesSwitch, so never fold.
    const docked = { sidebarDocked: true, dock: true, split: true, sidebarAlone: false }
    expect(listHeaderCompact(240, docked)).toEqual({ foldLinks: false, foldLayout: false })

    // Desktop 2-pane (3-segment layout switch + ShowPanes + 4 actions): wide keeps all, narrow folds links, ultra-narrow folds layout too.
    const desktop2 = { sidebarDocked: false, dock: true, split: true, sidebarAlone: true }
    expect(listHeaderCompact(null, desktop2)).toEqual({ foldLinks: false, foldLayout: false })
    expect(listHeaderCompact(384, desktop2)).toEqual({ foldLinks: false, foldLayout: false })
    expect(listHeaderCompact(320, desktop2)).toEqual({ foldLinks: true, foldLayout: false })
    expect(listHeaderCompact(284, desktop2)).toEqual({ foldLinks: true, foldLayout: false })
    expect(listHeaderCompact(240, desktop2)).toEqual({ foldLinks: true, foldLayout: true })

    // Tablet 2-pane (2-segment switch): 320px default keeps HeaderLinks directly visible; narrowing folds progressively.
    const tablet2 = { sidebarDocked: false, dock: false, split: true, sidebarAlone: true }
    expect(listHeaderCompact(320, tablet2)).toEqual({ foldLinks: false, foldLayout: false })
    expect(listHeaderCompact(290, tablet2)).toEqual({ foldLinks: true, foldLayout: false })
    expect(listHeaderCompact(240, tablet2)).toEqual({ foldLinks: true, foldLayout: true })

    // Phone (no layout switch): 360px keeps HeaderLinks; drawer dragged to 240px folds links only.
    const phone = { sidebarDocked: false, dock: false, split: false, sidebarAlone: true }
    expect(listHeaderCompact(360, phone)).toEqual({ foldLinks: false, foldLayout: false })
    expect(listHeaderCompact(240, phone)).toEqual({ foldLinks: true, foldLayout: false })

    // Session-only drawer on md+ (sidebar sits beside the list, so no PanesLead on the list header).
    const drawerSplit = { sidebarDocked: false, dock: true, split: true, sidebarAlone: false }
    expect(listHeaderCompact(280, drawerSplit)).toEqual({ foldLinks: false, foldLayout: false })
    expect(listHeaderCompact(240, drawerSplit)).toEqual({ foldLinks: true, foldLayout: false })
  })
})

describe('Alt+F', () => {
  it('goes to the session only and back to the layout before it', () => {
    for (const from of ['full', 'list'] as const) {
      useLayoutPrefs.setState({ layout: from })
      useLayoutPrefs.getState().toggleSessionOnly()
      expect(useLayoutPrefs.getState().layout).toBe('session')
      useLayoutPrefs.getState().toggleSessionOnly()
      expect(useLayoutPrefs.getState().layout).toBe(from)
    }
  })

  it('back from a session only picked in the switch, too', () => {
    useLayoutPrefs.setState({ layout: 'list' })
    useLayoutPrefs.getState().setLayout('session')
    useLayoutPrefs.getState().toggleSessionOnly()
    expect(useLayoutPrefs.getState().layout).toBe('list')
  })

  it('toggles on Alt+F by the key, and not with Ctrl, Cmd or Shift, nor when off', () => {
    const { rerender } = renderHook(({ on }) => useLayoutShortcut(on), { initialProps: { on: true } })
    press({ code: 'KeyF', key: 'ƒ', altKey: true, ctrlKey: true })
    press({ code: 'KeyF', altKey: true, metaKey: true })
    press({ code: 'KeyF', altKey: true, shiftKey: true })
    press({ code: 'KeyF', key: 'f' })
    expect(useLayoutPrefs.getState().layout).toBe('full')
    press({ code: 'KeyF', key: 'ƒ', altKey: true })
    expect(useLayoutPrefs.getState().layout).toBe('session')
    press({ code: 'KeyF', key: 'ƒ', altKey: true })
    expect(useLayoutPrefs.getState().layout).toBe('full')
    rerender({ on: false })
    press({ code: 'KeyF', altKey: true })
    expect(useLayoutPrefs.getState().layout).toBe('full')
  })
})

describe('the panes when the screen changes (a phone rotated, a Fold opened)', () => {
  it('keep their hooks in order while the media queries flip: no crash, and the widest layout shown', async () => {
    const { act: actNow, renderHook: render } = await import('@testing-library/react')
    const { usePanes } = await import('./layout-prefs')
    let width = 390
    const listeners = new Set<() => void>()
    vi.stubGlobal('matchMedia', (query: string) => ({
      get matches() {
        return width >= Number(/(\d+)rem/.exec(query)![1]) * 16
      },
      media: query,
      addEventListener: (_: string, l: () => void) => listeners.add(l),
      removeEventListener: (_: string, l: () => void) => listeners.delete(l),
    }))
    const { result } = render(() => usePanes(true))
    expect(result.current).toMatchObject({ shown: null, sidebarDocked: false, listInDrawer: true, readingIn: null })
    const at = (w: number) =>
      actNow(() => {
        width = w
        for (const l of listeners) l()
      })
    at(900)
    expect(result.current).toMatchObject({
      shown: 'list',
      sidebarDocked: false,
      listInDrawer: false,
      sidebarAlone: true,
      readingIn: 'list',
    })
    at(1440)
    expect(result.current).toMatchObject({
      shown: 'full',
      sidebarDocked: true,
      listInDrawer: false,
      sidebarAlone: false,
      readingIn: 'sidebar',
    })
    actNow(() => useLayoutPrefs.getState().setLayout('session'))
    expect(result.current).toMatchObject({
      shown: 'session',
      sidebarDocked: false,
      listInDrawer: true,
      sidebarAlone: false,
      readingIn: 'session',
    })
    at(390)
    expect(useLayoutPrefs.getState().layout).toBe('session')
    vi.unstubAllGlobals()
  })
})

describe('the browser full screen', () => {
  it("follows fullscreenchange, however it was left (Esc is the browser's)", () => {
    const { result } = renderHook(() => useFullScreen())
    expect(result.current).toBe(false)
    const element = document.documentElement
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => element })
    act(() => void document.dispatchEvent(new Event('fullscreenchange')))
    expect(result.current).toBe(true)
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => null })
    act(() => void document.dispatchEvent(new Event('fullscreenchange')))
    expect(result.current).toBe(false)
  })
})
