import { useAttachmentDrafts } from '@/lib/attachment-drafts'
import { draftKey, useDrafts } from '../store'

/** Whether this session's message box holds a draft: text (not only spaces), quotes, or pictures and files
 *  (added, on their way, or being read). Something the owner is writing, never to be covered. */
export function useDraftHeld(daemonId: string, sessionId: string): boolean {
  const key = draftKey(daemonId, sessionId)
  const text = useDrafts((s) => !!s.drafts[key]?.trim() || !!s.quotes[key]?.length)
  const attached = useAttachmentDrafts((all) => {
    const draft = all.get(key)
    return !!draft && (draft.pictures.length > 0 || draft.files.length > 0 || draft.pending > 0)
  })
  return text || attached
}
