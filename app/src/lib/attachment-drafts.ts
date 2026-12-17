import { create } from 'zustand'
import type { Attachment, ImageInput, Session } from './api/types'

export interface Picture {
  id: string
  blob: Blob
  type: ImageInput['media_type']
  preview: string
}

export interface FileItem {
  key: string
  file: File
  status: 'uploading' | 'ready' | 'error'
  sent: number
  error?: string
  retry?: boolean
  attachment?: Attachment
  upload?: AbortController
}

interface Draft {
  /** A new draft at the same address must never accept work from a discarded one. */
  owner: AbortController
  pictures: Picture[]
  pending: number
  pendingBytes: number
  error: string | null
  files: FileItem[]
  notice: string | null
  sending: number
}

export const emptyDraft = (): Draft => ({
  owner: new AbortController(),
  pictures: [],
  pending: 0,
  pendingBytes: 0,
  error: null,
  files: [],
  notice: null,
  sending: 0,
})

// Like text drafts, scoped to the daemon and session. Files and blob URLs never enter persistent storage.
export const useAttachmentDrafts = create(() => new Map<string, Draft>())
export const attachmentDraft = (key: string) => useAttachmentDrafts.getState().get(key)

// The active message still accepts the daemon's own file sizes. Bound the other drafts by both count
// and bytes (including pictures waiting to be resized), evicting the least recently visited first.
export const MAX_DRAFTS = 8
const BACKGROUND_BYTES = 100 * 1024 * 1024
const size = (draft: Draft) =>
  draft.pendingBytes + draft.pictures.reduce((n, p) => n + p.blob.size, 0) + draft.files.reduce((n, f) => n + f.file.size, 0)

function release(old: Draft, next?: Draft) {
  if (!next) old.owner.abort()
  for (const p of old.pictures) if (!next?.pictures.includes(p)) URL.revokeObjectURL(p.preview)
  for (const f of old.files) if (f.upload && !next?.files.some((item) => item.key === f.key)) f.upload.abort()
}

const shown = new Set<string>()

function commit(drafts: Map<string, Draft>) {
  let remaining = BACKGROUND_BYTES
  let slots = MAX_DRAFTS
  for (const key of shown) if (drafts.has(key)) slots--
  for (const [id, draft] of [...drafts].reverse()) {
    if (shown.has(id)) continue
    const bytes = size(draft)
    if (slots > 0 && bytes <= remaining) {
      slots--
      remaining -= bytes
    } else {
      drafts.delete(id)
      release(draft)
    }
  }
  useAttachmentDrafts.setState(drafts, true)
}

/** Returning to a draft makes it the most recent. Progress events in the background never do. */
export function showAttachments(key: string) {
  shown.add(key)
  const draft = attachmentDraft(key)
  if (draft) {
    const drafts = new Map(useAttachmentDrafts.getState())
    drafts.delete(key)
    drafts.set(key, draft)
    commit(drafts)
  }
  return () => {
    shown.delete(key)
    if (attachmentDraft(key)) commit(new Map(useAttachmentDrafts.getState()))
  }
}

export function saveAttachments(key: string, draft: Draft) {
  const drafts = new Map(useAttachmentDrafts.getState())
  const old = drafts.get(key)
  if (old) release(old, draft)
  if (draft.pictures.length || draft.pending || draft.error || draft.files.length || draft.notice || draft.sending) drafts.set(key, draft)
  else drafts.delete(key)
  commit(drafts)
}

export function forgetAttachments(matches: (key: string) => boolean) {
  if (!useAttachmentDrafts.getState().size) return
  const drafts = new Map(useAttachmentDrafts.getState())
  for (const [key, draft] of drafts) {
    if (!matches(key)) continue
    drafts.delete(key)
    release(draft)
  }
  if (drafts.size !== useAttachmentDrafts.getState().size) useAttachmentDrafts.setState(drafts, true)
}

export function forgetSessionAttachments(daemonId: string, sessionId: string) {
  forgetAttachments((key) => key === `${daemonId}/${sessionId}`)
}

/** Also catches sessions archived elsewhere. Temporary absence during a reconnect is not an archive. */
export function forgetEndedAttachments(daemonId: string, sessions: Session[]) {
  if (!useAttachmentDrafts.getState().size) return
  for (const session of sessions) {
    if ((session.archived_at || session.interrupted_at) && attachmentDraft(`${daemonId}/${session.id}`))
      forgetSessionAttachments(daemonId, session.id)
  }
}
