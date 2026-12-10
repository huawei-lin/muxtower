import { create } from 'zustand'

interface SideChatState {
  openByKey: Record<string, boolean>
  quoteByKey: Record<string, string | null>
  draftByKey: Record<string, string>
  focusTick: number
  open: (key: string, quote?: string | null) => void
  close: (key: string) => void
  toggle: (key: string) => void
  setQuote: (key: string, quote: string | null) => void
  setDraft: (key: string, draft: string) => void
}

/** Per-session UI state for the side chat panel (open/closed, attached quote, draft text, focus trigger). */
export const useSideChatStore = create<SideChatState>((set) => ({
  openByKey: {},
  quoteByKey: {},
  draftByKey: {},
  focusTick: 0,
  open: (key, quote) =>
    set((s) => ({
      openByKey: { ...s.openByKey, [key]: true },
      quoteByKey: quote !== undefined ? { ...s.quoteByKey, [key]: quote || null } : s.quoteByKey,
      focusTick: s.focusTick + 1,
    })),
  close: (key) => set((s) => ({ openByKey: { ...s.openByKey, [key]: false } })),
  toggle: (key) =>
    set((s) => {
      const next = !s.openByKey[key]
      return {
        openByKey: { ...s.openByKey, [key]: next },
        focusTick: next ? s.focusTick + 1 : s.focusTick,
      }
    }),
  setQuote: (key, quote) => set((s) => ({ quoteByKey: { ...s.quoteByKey, [key]: quote } })),
  setDraft: (key, draft) => set((s) => ({ draftByKey: { ...s.draftByKey, [key]: draft } })),
}))
