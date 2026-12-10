import { useCallback } from 'react'
import { create } from 'zustand'
import { MAX_IMAGES, shrink, type Attachment } from '../images'

/** Lets the browser paint (a placeholder) before the work that follows. */
const painted = () => new Promise<void>((resolve) => requestAnimationFrame(() => setTimeout(resolve, 0)))

const EMPTY: Attachment[] = []

interface AttachmentDrafts {
  items: Record<string, Attachment[]>
  pending: Record<string, number>
  error: Record<string, string>
}

/** Per-session unsent picture attachments (kept in memory while switching sessions). */
export const useAttachmentDrafts = create<AttachmentDrafts>(() => ({ items: {}, pending: {}, error: {} }))

/** Clears all kept picture drafts and revokes their object URLs (for tests). */
export function clearAttachmentDrafts() {
  const { items } = useAttachmentDrafts.getState()
  Object.values(items).forEach((list) => list.forEach((a) => URL.revokeObjectURL(a.preview)))
  useAttachmentDrafts.setState({ items: {}, pending: {}, error: {} })
}

/** The pictures attached to the message being written for `draftKey`, up to MAX_IMAGES, and how many are still
 *  being made small (`pending`: shown as placeholders at once, a large photo takes a moment). Kept in memory
 *  across session switches; each preview's object URL is revoked when it is removed or sent. */
export function useAttachments(draftKey: string) {
  const items = useAttachmentDrafts((s) => s.items[draftKey] ?? EMPTY)
  const pending = useAttachmentDrafts((s) => s.pending[draftKey] ?? 0)
  const error = useAttachmentDrafts((s) => s.error[draftKey] ?? null)

  const setError = useCallback(
    (message: string | null) =>
      useAttachmentDrafts.setState((s) => {
        const next = { ...s.error }
        if (message) next[draftKey] = message
        else delete next[draftKey]
        return { error: next }
      }),
    [draftKey],
  )

  const add = useCallback(
    async (files: File[]) => {
      const key = draftKey
      useAttachmentDrafts.setState((s) => {
        const next = { ...s.error }
        delete next[key]
        return { error: next }
      })
      const cur = useAttachmentDrafts.getState()
      const room = Math.max(0, MAX_IMAGES - (cur.items[key]?.length ?? 0) - (cur.pending[key] ?? 0))
      if (files.length > room) setError(`Up to ${MAX_IMAGES} pictures in a message.`)
      const taken = files.slice(0, room)
      if (!taken.length) return
      useAttachmentDrafts.setState((s) => ({ pending: { ...s.pending, [key]: (s.pending[key] ?? 0) + taken.length } }))
      for (const file of taken) {
        try {
          await painted()
          const { blob, type } = await shrink(file)
          const item = { id: crypto.randomUUID(), blob, type, preview: URL.createObjectURL(blob) }
          useAttachmentDrafts.setState((s) => {
            const list = s.items[key] ?? EMPTY
            if (list.length >= MAX_IMAGES) {
              URL.revokeObjectURL(item.preview)
              return s
            }
            return { items: { ...s.items, [key]: [...list, item] } }
          })
        } catch {
          useAttachmentDrafts.setState((s) => ({ error: { ...s.error, [key]: 'Could not read that picture.' } }))
        } finally {
          useAttachmentDrafts.setState((s) => {
            const left = (s.pending[key] ?? 1) - 1
            const next = { ...s.pending }
            if (left > 0) next[key] = left
            else delete next[key]
            return { pending: next }
          })
        }
      }
    },
    [draftKey, setError],
  )

  const remove = useCallback(
    (id: string) => {
      const key = draftKey
      useAttachmentDrafts.setState((s) => {
        const list = s.items[key] ?? EMPTY
        list.filter((a) => a.id === id).forEach((a) => URL.revokeObjectURL(a.preview))
        const rest = list.filter((a) => a.id !== id)
        const next = { ...s.items }
        if (rest.length) next[key] = rest
        else delete next[key]
        return { items: next }
      })
    },
    [draftKey],
  )

  /** Hands the pictures over for sending and empties this session's box (their previews go). */
  const take = useCallback(() => {
    const key = draftKey
    const taken = useAttachmentDrafts.getState().items[key] ?? EMPTY
    taken.forEach((a) => URL.revokeObjectURL(a.preview))
    useAttachmentDrafts.setState((s) => {
      if (!(key in s.items)) return s
      const next = { ...s.items }
      delete next[key]
      return { items: next }
    })
    return taken
  }, [draftKey])

  /** Puts pictures that could not be sent back (with new previews). */
  const restore = useCallback(
    (back: Attachment[]) => {
      if (!back.length) return
      const key = draftKey
      useAttachmentDrafts.setState((s) => {
        const now = s.items[key] ?? EMPTY
        const restored = back.map((a) => ({ ...a, preview: URL.createObjectURL(a.blob) }))
        const combined = [...restored, ...now]
        combined.slice(MAX_IMAGES).forEach((a) => URL.revokeObjectURL(a.preview))
        return { items: { ...s.items, [key]: combined.slice(0, MAX_IMAGES) } }
      })
    },
    [draftKey],
  )

  const dismissError = useCallback(() => setError(null), [setError])
  return { items, pending, error, dismissError, add, remove, take, restore }
}
