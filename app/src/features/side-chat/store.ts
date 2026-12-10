import { create } from 'zustand'
import type { AskSideChat } from '@/lib/api/types'

export interface PendingSideChat {
  requestId: number
  payload: AskSideChat
}

export interface FailedSideChat {
  payload: AskSideChat
  error: string
}

interface SideChatState {
  openByKey: Record<string, boolean>
  quoteByKey: Record<string, string | null>
  draftByKey: Record<string, string>
  pendingByKey: Record<string, PendingSideChat | null>
  failedByKey: Record<string, FailedSideChat | null>
  focusTick: number
  nextRequestId: number
  open: (key: string, quote?: string | null) => void
  close: (key: string) => void
  toggle: (key: string) => void
  setQuote: (key: string, quote: string | null) => void
  setDraft: (key: string, draft: string) => void
  startPending: (key: string, payload: AskSideChat) => number
  finishPending: (key: string, requestId: number) => void
  failPending: (key: string, requestId: number, payload: AskSideChat, error: string) => void
  clearFailed: (key: string) => void
}

/** Per-session UI and in-flight request state for the side chat panel. */
export const useSideChatStore = create<SideChatState>((set) => ({
  openByKey: {},
  quoteByKey: {},
  draftByKey: {},
  pendingByKey: {},
  failedByKey: {},
  focusTick: 0,
  nextRequestId: 1,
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
  startPending: (key, payload) => {
    let requestId = 0
    set((s) => {
      requestId = s.nextRequestId
      return {
        nextRequestId: s.nextRequestId + 1,
        pendingByKey: { ...s.pendingByKey, [key]: { requestId, payload } },
        failedByKey: { ...s.failedByKey, [key]: null },
      }
    })
    return requestId
  },
  finishPending: (key, requestId) =>
    set((s) => {
      if (s.pendingByKey[key]?.requestId !== requestId) return s
      return {
        pendingByKey: { ...s.pendingByKey, [key]: null },
        failedByKey: { ...s.failedByKey, [key]: null },
      }
    }),
  failPending: (key, requestId, payload, error) =>
    set((s) => {
      if (s.pendingByKey[key]?.requestId !== requestId) return s
      return {
        pendingByKey: { ...s.pendingByKey, [key]: null },
        failedByKey: { ...s.failedByKey, [key]: { payload, error } },
      }
    }),
  clearFailed: (key) => set((s) => ({ failedByKey: { ...s.failedByKey, [key]: null } })),
}))
