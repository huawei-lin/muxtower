import { attachmentDraft, emptyDraft, saveAttachments, useAttachmentDrafts, type FileItem } from '@/lib/attachment-drafts'
import { UploadError, useUploadAttachment } from '../api/use-upload-attachment'
import { MAX_FILES } from '../files'
import { draftKey } from '../store'

export type { FileItem } from '@/lib/attachment-drafts'

/** Uploads belong to the draft, so progress, completion and retry survive navigation. */
export function useFiles(daemonId: string, sessionId: string, enabled = true) {
  const key = draftKey(daemonId, sessionId)
  const upload = useUploadAttachment(daemonId, sessionId)
  const draft = useAttachmentDrafts((s) => (enabled ? s.get(key) : undefined))
  const items = draft?.files ?? []

  const start = (item: FileItem) => {
    const control = new AbortController()
    const current = attachmentDraft(key)
    if (!current?.files.includes(item)) return
    saveAttachments(key, {
      ...current,
      files: current.files.map((f) =>
        f === item ? { ...item, upload: control, status: 'uploading', sent: 0, error: undefined, retry: undefined } : f,
      ),
    })
    const patch = (change: Partial<FileItem>) => {
      const now = attachmentDraft(key)
      if (control.signal.aborted || !now?.files.some((f) => f.upload === control)) return
      saveAttachments(key, { ...now, files: now.files.map((f) => (f.upload === control ? { ...f, ...change } : f)) })
    }
    upload(item.file, (sent) => patch({ sent }), control.signal).then(
      (attachment) => patch({ status: 'ready', sent: item.file.size, attachment, upload: undefined }),
      (e: unknown) => {
        if (control.signal.aborted) return
        const network = !(e instanceof UploadError) || e.kind === 'network'
        patch({ status: 'error', error: network ? 'Upload failed' : e.message, retry: network, upload: undefined })
      },
    )
  }

  const add = (files: File[]) => {
    if (!files.length) return
    const current = attachmentDraft(key) ?? emptyDraft()
    const taken = files.slice(0, MAX_FILES - current.files.length)
    const notice =
      files.length > taken.length
        ? `Up to ${MAX_FILES} files in a message: ${taken.length ? `added ${taken.length} of ${files.length}` : 'none added'}.`
        : null
    const added = taken.map((file): FileItem => ({ key: crypto.randomUUID(), file, status: 'uploading', sent: 0 }))
    saveAttachments(key, { ...current, notice, files: [...current.files, ...added] })
    added.forEach(start)
  }
  const retry = (id: string) => {
    const item = attachmentDraft(key)?.files.find((f) => f.key === id)
    if (item?.retry) start(item)
  }
  const remove = (id: string) => {
    const now = attachmentDraft(key)
    if (now) saveAttachments(key, { ...now, files: now.files.filter((f) => f.key !== id) })
  }
  const dismissNotice = () => {
    const now = attachmentDraft(key)
    if (now) saveAttachments(key, { ...now, notice: null })
  }
  const uploading = items.filter((i) => i.status === 'uploading').length
  const ready = items.filter((i) => i.status === 'ready').length
  return { items, uploading, ready, signal: draft?.owner.signal, notice: draft?.notice, dismissNotice, add, retry, remove }
}
