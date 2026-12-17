import { useEffect, useState, useSyncExternalStore, type RefObject } from 'react'
import { matches } from './shortcuts'
import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { SIDEBAR_QUERY, SPLIT_QUERY, useMediaQuery } from './use-media-query'
import { mergeWithDefaults } from './persist-merge'

/**
 * The layout, one value per browser: sidebar, list and session (`full`), list and session (`list`), or
 * the session only (`session`). A pane it leaves out is in the one drawer instead (`useLayoutDrawer`),
 * laid out as it would dock, never resizing the session (a terminal keeps its size). The list leaves
 * only beside a session: with none open it is the page.
 *
 * What is saved is what was picked: a narrow screen shows the widest layout it can (`shownLayout`) and
 * never writes that back, so a Fold unfolded shows the saved one again.
 */
export type Layout = 'full' | 'list' | 'session'
export const LAYOUTS: readonly Layout[] = ['full', 'list', 'session']

export const LAYOUT_LABEL: Record<Layout, string> = {
  full: 'Sidebar, list and session',
  list: 'List and session',
  session: 'Session only',
}

export const SIDEBAR_WIDTH_MIN = 180
export const SIDEBAR_WIDTH_MAX = 420
export const LIST_WIDTH_MIN = 240
export const LIST_WIDTH_MAX = 560
export const SIDE_CHAT_WIDTH_MIN = 240
export const SIDE_CHAT_WIDTH_MAX = 720
export const MAIN_MIN_WIDTH = 320

/** Pane widths below which the session list header folds secondary controls into its menu so nothing
 *  overflows and the title keeps room. Kept below the responsive defaults that show links directly
 *  (320 px on tablets, 360 px on phones, 384 px at `xl`). */
const FOLD_LINKS_WIDTH = { threePanes: 344, twoPanes: 312, phone: 284, drawer: 252 } as const
const FOLD_LAYOUT_WIDTH = { threePanes: 284, twoPanes: 258 } as const

export interface ListHeaderCompact {
  /** Move Inbox and Daemons links from the list header into the list menu. */
  foldLinks: boolean
  /** Move the layout switch from the list header into the list menu. */
  foldLayout: boolean
}

const UNCOMPACT: ListHeaderCompact = { foldLinks: false, foldLayout: false }

/** Which header controls should fold into the list menu at a given list pane width. */
export function listHeaderCompact(
  width: number | null,
  panes: Pick<Panes, 'sidebarDocked' | 'dock' | 'split' | 'sidebarAlone'>,
): ListHeaderCompact {
  if (panes.sidebarDocked || width === null || width <= 0) return UNCOMPACT
  if (!panes.sidebarAlone) {
    return { foldLinks: width < (panes.split ? FOLD_LINKS_WIDTH.drawer : FOLD_LINKS_WIDTH.phone), foldLayout: false }
  }
  if (!panes.split) return { foldLinks: width < FOLD_LINKS_WIDTH.phone, foldLayout: false }
  const mode = panes.dock ? 'threePanes' : 'twoPanes'
  return { foldLinks: width < FOLD_LINKS_WIDTH[mode], foldLayout: width < FOLD_LAYOUT_WIDTH[mode] }
}

/** Tracks the session list pane's width via `ResizeObserver` and only re-renders when a folding threshold
 *  is crossed, so live dragging stays cheap. */
export function useListHeaderCompact(
  ref: RefObject<HTMLElement | null>,
  panes: Pick<Panes, 'sidebarDocked' | 'dock' | 'split' | 'sidebarAlone'>,
): ListHeaderCompact {
  const { sidebarDocked, dock, split, sidebarAlone } = panes
  const active = !sidebarDocked
  const [compact, setCompact] = useState<ListHeaderCompact>(UNCOMPACT)
  useEffect(() => {
    if (!active) return
    const el = ref.current
    if (!el) return
    const update = () => {
      const width = Math.round(el.getBoundingClientRect().width)
      const next = listHeaderCompact(width > 0 ? width : null, { sidebarDocked, dock, split, sidebarAlone })
      setCompact((prev) => (prev.foldLinks === next.foldLinks && prev.foldLayout === next.foldLayout ? prev : next))
    }
    update()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(update)
    ro.observe(el)
    return () => ro.disconnect()
  }, [ref, active, sidebarDocked, dock, split, sidebarAlone])
  return active ? compact : UNCOMPACT
}
/** Clamps a pane width to `[min, max]`, rounded to whole CSS pixels. */
export function clampPaneWidth(width: number, min: number, max: number): number {
  const ceiling = Math.max(min, max)
  return Math.round(Math.min(ceiling, Math.max(min, width)))
}

/** CSS width for the docked navigation sidebar when customised; caps at 35vw so a narrower window keeps room. */
export const sidebarWidthCss = (width: number) =>
  `clamp(${SIDEBAR_WIDTH_MIN}px, ${width}px, max(${SIDEBAR_WIDTH_MIN}px, min(${SIDEBAR_WIDTH_MAX}px, 35vw)))`

/** CSS width for the navigation sidebar drawer when customised; caps at 88vw on phones and tablets. */
export const sidebarDrawerWidthCss = (width: number) =>
  `clamp(${SIDEBAR_WIDTH_MIN}px, ${width}px, max(${SIDEBAR_WIDTH_MIN}px, min(${SIDEBAR_WIDTH_MAX}px, 88vw)))`

/** CSS width for the docked session list when customised; always leaves MAIN_MIN_WIDTH for the pane beside it. */
export const listWidthCss = (width: number) =>
  `clamp(${LIST_WIDTH_MIN}px, ${width}px, max(${LIST_WIDTH_MIN}px, min(${LIST_WIDTH_MAX}px, calc(100% - ${MAIN_MIN_WIDTH}px))))`

/** CSS width for the session list drawer on phones when customised; caps at 92vw. */
export const listDrawerWidthCss = (width: number) =>
  `clamp(${LIST_WIDTH_MIN}px, ${width}px, max(${LIST_WIDTH_MIN}px, min(${LIST_WIDTH_MAX}px, 92vw)))`

/** CSS width for the docked side chat panel when customised; always leaves MAIN_MIN_WIDTH for the session pane. */
export const sideChatWidthCss = (width: number) =>
  `clamp(${SIDE_CHAT_WIDTH_MIN}px, ${width}px, max(${SIDE_CHAT_WIDTH_MIN}px, min(${SIDE_CHAT_WIDTH_MAX}px, calc(100% - ${MAIN_MIN_WIDTH}px))))`

/** CSS width for the overlay side chat panel when customised; caps at 96vw on phones and tablets. */
export const sideChatOverlayWidthCss = (width: number) =>
  `clamp(${SIDE_CHAT_WIDTH_MIN}px, ${width}px, max(${SIDE_CHAT_WIDTH_MIN}px, min(${SIDE_CHAT_WIDTH_MAX}px, 96vw)))`
interface LayoutPrefs {
  layout: Layout
  /** Where Alt+F goes back to from `session`: the layout before it. */
  previous: Layout
  /** Docked navigation sidebar width in px, or `null` for the responsive default. */
  sidebarWidth: number | null
  /** Docked session list width in px, or `null` for the responsive default. */
  listWidth: number | null
  /** Side chat panel width in px, or `null` for the responsive default. */
  sideChatWidth: number | null
  setLayout: (layout: Layout) => void
  /** Alt+F: the session only, or back to the layout before it. */
  toggleSessionOnly: () => void
  setSidebarWidth: (width: number | null) => void
  setListWidth: (width: number | null) => void
  setSideChatWidth: (width: number | null) => void
}

const isLayout = (v: unknown): v is Layout => typeof v === 'string' && (LAYOUTS as readonly string[]).includes(v)
const validPaneWidth = (v: unknown, min: number, max: number): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? clampPaneWidth(v, min, max) : null

/** Version 1 kept two booleans: the sidebar shown, the list shown. Each pair as the layout it was. */
export function migrateLayout(persisted: unknown, version: number): unknown {
  if (version >= 2 || !persisted || typeof persisted !== 'object') return persisted
  const old = persisted as { sidebar?: unknown; list?: unknown }
  const sidebar = typeof old.sidebar === 'boolean' ? old.sidebar : true
  const list = typeof old.list === 'boolean' ? old.list : true
  const layout: Layout = sidebar ? 'full' : list ? 'list' : 'session'
  return { layout, previous: 'full' }
}

export const useLayoutPrefs = create<LayoutPrefs>()(
  persist(
    (set) => ({
      layout: 'full',
      previous: 'full',
      sidebarWidth: null,
      listWidth: null,
      sideChatWidth: null,
      setLayout: (layout) => set((s) => (s.layout === layout ? s : layout === 'session' ? { layout, previous: s.layout } : { layout })),
      toggleSessionOnly: () =>
        set((s) =>
          s.layout === 'session' ? { layout: s.previous === 'session' ? 'full' : s.previous } : { layout: 'session', previous: s.layout },
        ),
      setSidebarWidth: (width) =>
        set({ sidebarWidth: width === null ? null : clampPaneWidth(width, SIDEBAR_WIDTH_MIN, SIDEBAR_WIDTH_MAX) }),
      setListWidth: (width) => set({ listWidth: width === null ? null : clampPaneWidth(width, LIST_WIDTH_MIN, LIST_WIDTH_MAX) }),
      setSideChatWidth: (width) =>
        set({ sideChatWidth: width === null ? null : clampPaneWidth(width, SIDE_CHAT_WIDTH_MIN, SIDE_CHAT_WIDTH_MAX) }),
    }),
    {
      name: 'muxtower.layout',
      version: 2,
      migrate: migrateLayout,
      merge: (persisted, current) => {
        const out = mergeWithDefaults(persisted, current)
        const raw = persisted && typeof persisted === 'object' ? (persisted as Record<string, unknown>) : {}
        return {
          ...out,
          layout: isLayout(out.layout) ? out.layout : 'full',
          previous: isLayout(out.previous) ? out.previous : 'full',
          sidebarWidth: validPaneWidth(raw.sidebarWidth, SIDEBAR_WIDTH_MIN, SIDEBAR_WIDTH_MAX),
          listWidth: validPaneWidth(raw.listWidth, LIST_WIDTH_MIN, LIST_WIDTH_MAX),
          sideChatWidth: validPaneWidth(raw.sideChatWidth, SIDE_CHAT_WIDTH_MIN, SIDE_CHAT_WIDTH_MAX),
        }
      },
    },
  ),
)

/** What a screen shows of the saved layout: the sidebar docks only from `lg`; below `md` (a phone) there
 *  is no layout, one pane at a time (null). */
export function shownLayout(saved: Layout, screen: { dock: boolean; split: boolean }): Layout | null {
  if (!screen.split) return null
  return saved === 'full' && !screen.dock ? 'list' : saved
}

/** The layouts this screen can show, widest first: the switch's segments and the palette's commands. */
export function layoutsFor(screen: { dock: boolean; split: boolean }): Layout[] {
  return screen.split ? LAYOUTS.filter((l) => l !== 'full' || screen.dock) : []
}

export interface Panes {
  /** From `md`: a layout at all (the switch, Alt+F); below it, one pane at a time. */
  split: boolean
  /** From `lg`: the sidebar could dock. */
  dock: boolean
  /** The layout on screen (null on a phone). */
  shown: Layout | null
  sidebarDocked: boolean
  /** The list is in the drawer (beside an open session it would leave): with the sidebar, from `md`. */
  listInDrawer: boolean
  /** The drawer holds the sidebar alone (the list, if any, stays where it is). */
  sidebarAlone: boolean
  /** Where the page's one live reading (the plan-usage chip) is, so exactly one shows: the docked sidebar's head,
   *  else the list's header while the list shows, else the session's header where the layout shows the session
   *  alone; none on a phone with a session open (one pane, no room). */
  readingIn: 'sidebar' | 'list' | 'session' | null
}

/** `Panes.readingIn`, from what the screen shows. */
export function readingIn(p: Pick<Panes, 'sidebarDocked' | 'listInDrawer' | 'shown'>): Panes['readingIn'] {
  if (p.sidebarDocked) return 'sidebar'
  if (!p.listInDrawer) return 'list'
  return p.shown === 'session' ? 'session' : null
}

/** Where each pane is on this screen, with a session open or not. Both media queries on every render:
 *  one skipped behind `&&` changed the hooks' order when it flipped (a Fold opened), and React crashed. */
export function usePanes(sessionOpen: boolean): Panes {
  const dock = useMediaQuery(SIDEBAR_QUERY)
  const split = useMediaQuery(SPLIT_QUERY)
  const saved = useLayoutPrefs((s) => s.layout)
  const shown = shownLayout(saved, { dock, split })
  const sidebarDocked = shown === 'full'
  const listInDrawer = sessionOpen && (!split || shown === 'session')
  return {
    split,
    dock,
    shown,
    sidebarDocked,
    listInDrawer,
    sidebarAlone: !sidebarDocked && !listInDrawer,
    readingIn: readingIn({ sidebarDocked, listInDrawer, shown }),
  }
}

/** Alt+F (Option+F), from anywhere on the page, like Live's Alt+L: the session only, or back. By the
 *  key's position (`code`), so Option's character on a Mac is never typed; never with Ctrl or Cmd. */
export function useLayoutShortcut(enabled: boolean) {
  useEffect(() => {
    if (!enabled) return
    const onKey = (e: KeyboardEvent) => {
      if (!matches('layout', e)) return
      e.preventDefault()
      useLayoutPrefs.getState().toggleSessionOnly()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [enabled])
}

/** The browser's full screen, where it has one (not every browser does: a car's may not). */
export const canFullScreen = () => typeof document !== 'undefined' && document.fullscreenEnabled === true

export function toggleFullScreen() {
  if (document.fullscreenElement) void document.exitFullscreen().catch(() => {})
  else void document.documentElement.requestFullscreen().catch(() => {})
}

const onFullScreenChange = (notify: () => void) => {
  document.addEventListener('fullscreenchange', notify)
  return () => document.removeEventListener('fullscreenchange', notify)
}

/** Whether the browser is in full screen now, kept right by `fullscreenchange` (it is left by Esc, the
 *  browser's own way out, which the page never intercepts). */
export function useFullScreen(): boolean {
  return useSyncExternalStore(
    onFullScreenChange,
    () => Boolean(document.fullscreenElement),
    () => false,
  )
}
