import { useEffect } from 'react'
import { type Picture, attachmentDraft, emptyDraft, saveAttachments, showAttachments, useAttachmentDrafts } from '@/lib/attachment-drafts'
import { base64, MAX_IMAGES, shrink } from '../images'
import { MAX_FILES } from '../files'

/** Lets the browser paint a placeholder before decoding a photo. */
const painted = () => new Promise<void>((resolve) => requestAnimationFrame(() => setTimeout(resolve, 0)))

export function useAttachments(key: string, enabled = true) {
  const draft = useAttachmentDrafts((s) => (enabled ? s.get(key) : undefined))
  useEffect(() => (enabled ? showAttachments(key) : undefined), [key, enabled])

  const add = async (files: File[]) => {
    const current = attachmentDraft(key) ?? emptyDraft()
    const taken = files.slice(0, MAX_IMAGES - current.pictures.length - current.pending)
    saveAttachments(key, {
      ...current,
      error: files.length > taken.length ? `Up to ${MAX_IMAGES} pictures in a message.` : null,
      pending: current.pending + taken.length,
      pendingBytes: current.pendingBytes + taken.reduce((n, f) => n + f.size, 0),
    })
    const owner = current.owner
    for (const file of taken) {
      await painted()
      if (owner.signal.aborted) return
      let picture: Picture | undefined
      try {
        const resized = await shrink(file)
        if (owner.signal.aborted) return
        picture = { ...resized, id: crypto.randomUUID(), preview: URL.createObjectURL(resized.blob) }
      } catch {
        // A failed decode still releases its reserved slot below.
      }
      const now = attachmentDraft(key)
      if (now?.owner !== owner) return
      const next = { ...now, pending: now.pending - 1, pendingBytes: now.pendingBytes - file.size }
      if (picture) next.pictures = [...now.pictures, picture]
      else next.error = 'Could not read that picture.'
      saveAttachments(key, next)
    }
  }

  const remove = (id: string) => {
    const now = attachmentDraft(key)
    if (now) saveAttachments(key, { ...now, pictures: now.pictures.filter((p) => p.id !== id) })
  }
  const dismissError = () => {
    const now = attachmentDraft(key)
    if (now) saveAttachments(key, { ...now, error: null })
  }
  return { items: draft?.pictures ?? [], pending: draft?.pending ?? 0, error: draft?.error, add, remove, dismissError }
}

/** Take both kinds together. A failed send restores the original message ahead of any newer attachments,
 * even if the composer unmounted. Discarding the draft invalidates an outstanding send. */
export function takeAttachments(key: string) {
  const draft = attachmentDraft(key)
  if (!draft || draft.pending || draft.files.some((f) => f.status === 'uploading')) return
  const readyFiles = draft.files.filter((f) => f.status === 'ready')
  const id = Symbol()
  const sending = new Map(draft.sending)
  sending.set(id, { pictures: draft.pictures, files: readyFiles })
  const summary = {
    images: draft.pictures.map(({ id: picId, blob, type }) => ({ id: picId, blob, type })),
    files: readyFiles.map((f) => f.file.name),
    attachments: readyFiles.flatMap((f) => (f.attachment ? [f.attachment.id] : [])),
  }
  saveAttachments(key, { ...emptyDraft(), owner: draft.owner, sending })
  return { ...receipt(key, id), summary }
}

// A dispatched request can outlive its draft. Keep only its address in the callbacks.
function receipt(key: string, id: symbol) {
  const valid = () => attachmentDraft(key)?.sending.has(id) === true
  const encode = () => {
    const draft = attachmentDraft(key)
    const payload = draft?.sending.get(id)
    if (!draft || !payload) return
    const signal = draft.owner.signal
    const ids = payload.files.flatMap((f) => (f.attachment ? [f.attachment.id] : []))
    const images = payload.pictures.map(({ blob, type }) => base64(blob, signal).then((data) => ({ media_type: type, data })))
    return Promise.all(images).then((images) => ({ images, ...(ids.length ? { attachments: ids } : {}) }))
  }
  const finish = (sent: boolean) => {
    const now = attachmentDraft(key)
    const payload = now?.sending.get(id)
    if (!now || !payload) return
    const next = { ...now, sending: new Map(now.sending) }
    next.sending.delete(id)
    const { pictures, files } = payload
    if (!sent) {
      const room = MAX_IMAGES - now.pending
      const restored: Picture[] = []
      for (const picture of pictures.slice(0, room)) {
        try {
          restored.push({ ...picture, preview: URL.createObjectURL(picture.blob) })
        } catch {
          next.error = 'Could not read that picture.'
        }
      }
      next.pictures = [...restored, ...now.pictures].slice(0, room)
      next.files = [...files, ...now.files].slice(0, MAX_FILES)
    }
    saveAttachments(key, next)
  }
  return { encode, valid, finish }
}
