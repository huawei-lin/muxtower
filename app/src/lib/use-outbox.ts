import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ConversationItem } from './api/types'
import {
  CONFIRM_MS,
  GRACE_MS,
  confirmed,
  delivered,
  isUnechoed,
  newestSeq,
  stateOf,
  useOutbox,
  type Outgoing,
  type OutgoingAttachments,
  type ShownOutgoing,
} from './outbox'

const NONE: Outgoing[] = []
const NO_PREFIXES: readonly string[] = []

/** What a message box sends, told to the outbox: `sent` once its request went through, `failed` (and why)
 *  if it did not: it stays at the conversation's end, said not sent, with Retry. */
export type Track = (
  text: string,
  attached?: OutgoingAttachments,
) => { sent: (result?: { held: boolean }) => void; failed: (error: Error) => void }

/** Why a message was not sent, as said under it: the daemon's reason, or that nothing answered. */
export const whyNotSent = (error: Error) => (error instanceof TypeError ? 'No answer from the daemon' : error.message)

/** The messages sent to a session that its conversation does not have yet, to show at its end, and
 *  `track` for its message box. A message the conversation has is dropped. One sent while the agent works
 *  (`working`) is queued: the agent takes it in after its current step. One the conversation still lacks a
 *  moment after the session stopped working did not go in (kept, with its text, to send again or put
 *  away); one it lacks after `CONFIRM_MS` while the agent works is shown as unconfirmed. A command to the agent's
 *  CLI (a slash command, or a line starting with one of `shellPrefixes`), which the conversation may never record,
 *  is not waited for there where the session confirms a typed message's Enter (`submitChecked`): it leaves once
 *  delivered (`delivered`). Without that, it is waited for as any message. */
export function useOutgoing(
  daemonId: string,
  sessionId: string,
  items: ConversationItem[] | undefined,
  working = false,
  atPrompt = false,
  shellPrefixes: readonly string[] = NO_PREFIXES,
  submitChecked = false,
) {
  const key = `${daemonId}/${sessionId}`
  const sent = useOutbox((s) => s.sent[key]) ?? NONE
  const { add, settle, fail, confirm, remove, release } = useOutbox.getState()
  const done = useMemo(() => confirmed(sent, items ?? []), [sent, items])
  const ran = useMemo(() => sent.filter((m) => m.seq === undefined && !done.has(m.id) && delivered(m, working)), [sent, done, working])
  const open = sent.filter((m) => m.seq === undefined && !done.has(m.id) && !ran.includes(m))
  const [now, setNow] = useState(() => Date.now())
  const [idleSince, setIdleSince] = useState<number | null>(() => (working ? null : Date.now()))
  const busy = useRef(working)
  busy.current = working

  // The conversation has them: they are its own items now.
  useEffect(() => {
    if (done.size) confirm(key, done)
  }, [done, key, confirm])

  // Delivered commands the conversation may never show: gone, not said not sent.
  useEffect(() => {
    if (ran.length)
      remove(
        key,
        ran.map((m) => m.id),
      )
  }, [ran, key, remove])

  useEffect(() => {
    setIdleSince(working ? null : Date.now())
    setNow(Date.now())
  }, [working])

  // The dialog has gone: the hub types in what it held for it now.
  useEffect(() => {
    if (!atPrompt) release(key)
  }, [atPrompt, key, release])

  // Wake up when the next one is due to change: waited too long, or not gone in.
  const due = open
    .filter((m) => !m.sending && m.failed === undefined)
    .flatMap((m) => {
      const state = stateOf(m, now, idleSince, atPrompt)
      if (state === 'undelivered' || state === 'held') return []
      const times = idleSince === null ? [] : [Math.max(idleSince, m.sentAt) + GRACE_MS]
      return state === 'waiting' ? [...times, m.sentAt + CONFIRM_MS] : times
    })
  const next = due.length ? Math.min(...due) : null
  useEffect(() => {
    if (next === null) return
    const timer = setTimeout(() => setNow(Date.now()), Math.max(0, next - Date.now()))
    return () => clearTimeout(timer)
  }, [next])

  const pending: ShownOutgoing[] = open.map((m) => ({ ...m, state: stateOf(m, now, idleSince, atPrompt) }))
  const track = useCallback<Track>(
    (text, attached) => {
      const id = add(key, text, newestSeq(items), busy.current, attached, submitChecked && isUnechoed(text, shellPrefixes))
      return { sent: (result) => (result?.held ? remove(key, [id]) : settle(key, id)), failed: (error) => fail(key, id, whyNotSent(error)) }
    },
    [add, key, items, fail, remove, settle, shellPrefixes, submitChecked],
  )
  const dismiss = useCallback((id: string) => remove(key, [id]), [key, remove])
  return { pending, track: items ? track : undefined, dismiss }
}
