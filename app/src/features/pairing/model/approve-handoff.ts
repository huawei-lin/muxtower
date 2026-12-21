import { create } from 'zustand'
import type { RequestTicket } from './request-link'

/** A scanned request's ticket handed to the approve page from a scanner elsewhere in the app (Add a daemon ›
 *  Scan), in memory only: its secret never goes in an address. The page takes it once. */
interface Handoff {
  ticket: RequestTicket | null
  hand: (ticket: RequestTicket) => void
  take: () => RequestTicket | null
}

export const useApproveHandoff = create<Handoff>()((set, get) => ({
  ticket: null,
  hand: (ticket) => set({ ticket }),
  take: () => {
    const { ticket } = get()
    if (ticket) set({ ticket: null })
    return ticket
  },
}))
