import { useCallback } from 'react'
import { create } from 'zustand'
import type { Attachment } from '@/lib/api/types'
import { UploadError, useUploadAttachment } from '../api/use-upload-attachment'
import { MAX_FILES } from '../files'
import { draftKey as keyOf } from '../store'

export interface FileItem {
  key: string
  file: File
  status: 'uploading' | 'ready' | 'error'
  /** Bytes sent so far (uploading), of `file.size`. */
  sent: number
  /** What went wrong, in plain words (error). */
  error?: string
  /** It never got an answer: trying again may work. */
  retry?: boolean
  attachment?: Attachment
}

const EMPTY: FileItem[] = []

interface FileDrafts {
  items: Record<string, FileItem[]>
  notice: Record<string, string>
}

/** Per-session unsent file attachments (kept in memory across session switches so in-flight uploads finish). */
export const useFileDrafts = create<FileDrafts>(() => ({ items: {}, notice: {} }))

const running = new Map<string, AbortController>()

/** Clears all kept file drafts and aborts any in-flight uploads (for tests). */
export function clearFileDrafts() {
  running.forEach((c) => c.abort())
  running.clear()
  useFileDrafts.setState({ items: {}, notice: {} })
}

/** The files attached to the message being written (anything that is not sent as a picture), up to
 *  MAX_FILES. Each uploads as soon as it is added, its progress followed; one that fails says why and can
 *  be tried again (a network failure) or removed; it never holds the others back. Kept across session
 *  switches for this session until sent or removed. */
export function useFiles(daemonId: string, sessionId: string) {
  const draftKey = keyOf(daemonId, sessionId)
  const upload = useUploadAttachment(daemonId, sessionId)
  const items = useFileDrafts((s) => s.items[draftKey] ?? EMPTY)
  const notice = useFileDrafts((s) => s.notice[draftKey] ?? null)

  const setNotice = useCallback(
    (message: string | null) =>
      useFileDrafts.setState((s) => {
        const next = { ...s.notice }
        if (message) next[draftKey] = message
        else delete next[draftKey]
        return { notice: next }
      }),
    [draftKey],
  )

  const patch = useCallback((sessionKey: string, itemKey: string, change: Partial<FileItem>) => {
    useFileDrafts.setState((s) => {
      const list = s.items[sessionKey]
      if (!list?.some((item) => item.key === itemKey)) return s
      return {
        items: {
          ...s.items,
          [sessionKey]: list.map((item) => (item.key === itemKey ? { ...item, ...change } : item)),
        },
      }
    })
  }, [])

  const start = useCallback(
    (sessionKey: string, itemKey: string, file: File) => {
      const control = new AbortController()
      running.set(itemKey, control)
      patch(sessionKey, itemKey, { status: 'uploading', sent: 0, error: undefined, retry: undefined })
      upload(file, (sent) => patch(sessionKey, itemKey, { sent }), control.signal)
        .then(
          (attachment) => patch(sessionKey, itemKey, { status: 'ready', sent: file.size, attachment }),
          (e: unknown) => {
            if (control.signal.aborted) return // removed: nothing to say
            const network = !(e instanceof UploadError) || e.kind === 'network'
            patch(sessionKey, itemKey, { status: 'error', error: network ? 'Upload failed' : e.message, retry: network })
          },
        )
        .finally(() => {
          if (running.get(itemKey) === control) running.delete(itemKey)
        })
    },
    [patch, upload],
  )

  const add = useCallback(
    (files: File[]) => {
      const key = draftKey
      setNotice(null)
      if (!files.length) return
      const current = useFileDrafts.getState().items[key] ?? EMPTY
      const room = Math.max(0, MAX_FILES - current.length)
      const taken = files.slice(0, room)
      if (files.length > room)
        setNotice(`Up to ${MAX_FILES} files in a message: ${taken.length ? `added ${taken.length} of ${files.length}` : 'none added'}.`)
      const added = taken.map((file): FileItem => ({ key: crypto.randomUUID(), file, status: 'uploading', sent: 0 }))
      if (!added.length) return
      useFileDrafts.setState((s) => ({ items: { ...s.items, [key]: [...(s.items[key] ?? EMPTY), ...added] } }))
      added.forEach((item) => start(key, item.key, item.file))
    },
    [draftKey, setNotice, start],
  )

  const retry = useCallback(
    (itemKey: string) => {
      const key = draftKey
      const item = (useFileDrafts.getState().items[key] ?? EMPTY).find((i) => i.key === itemKey)
      if (item) start(key, item.key, item.file)
    },
    [draftKey, start],
  )

  const remove = useCallback(
    (itemKey: string) => {
      const key = draftKey
      running.get(itemKey)?.abort()
      running.delete(itemKey)
      useFileDrafts.setState((s) => {
        const rest = (s.items[key] ?? EMPTY).filter((i) => i.key !== itemKey)
        const next = { ...s.items }
        if (rest.length) next[key] = rest
        else delete next[key]
        return { items: next }
      })
    },
    [draftKey],
  )

  /** Hands over what is ready to send and empties this session's box (a failed one goes too). */
  const take = useCallback(() => {
    const key = draftKey
    const current = useFileDrafts.getState().items[key] ?? EMPTY
    const taken = current.filter((i) => i.status === 'ready')
    current.forEach((i) => {
      running.get(i.key)?.abort()
      running.delete(i.key)
    })
    useFileDrafts.setState((s) => {
      if (!(key in s.items)) return s
      const next = { ...s.items }
      delete next[key]
      return { items: next }
    })
    return taken
  }, [draftKey])

  /** Puts files whose message could not be sent back, ahead of any added since. */
  const restore = useCallback(
    (back: FileItem[]) => {
      if (!back.length) return
      const key = draftKey
      useFileDrafts.setState((s) => ({ items: { ...s.items, [key]: [...back, ...(s.items[key] ?? EMPTY)].slice(0, MAX_FILES) } }))
    },
    [draftKey],
  )

  const uploading = items.filter((i) => i.status === 'uploading').length
  const ready = items.filter((i) => i.status === 'ready').length
  const dismissNotice = useCallback(() => setNotice(null), [setNotice])
  return { items, uploading, ready, notice, dismissNotice, add, retry, remove, take, restore }
}
