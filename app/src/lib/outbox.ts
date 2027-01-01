import { create } from 'zustand'
import type { ConversationItem } from './api/types'
import { randomId } from './id'
import { isSlashCommand } from './slash-command'

/** How long a sent message waits to show up in its conversation before it is said to be unconfirmed. */
export const CONFIRM_MS = 60_000
/** How long a message the conversation lacks may wait once the session stopped working, before it is said
 *  not to have gone in (its transcript is read every second or two). */
export const GRACE_MS = 10_000

/** A picture sent with a message, kept as a Blob so it renders via `useObjectUrl` and can be resent. */
export interface OutgoingImage {
  id: string
  blob: Blob
  type: 'image/png' | 'image/jpeg' | 'image/gif' | 'image/webp'
}

export interface OutgoingAttachments {
  images?: OutgoingImage[]
  files?: string[]
  attachments?: string[]
}

/** A message sent to a session with a conversation, shown in it until the conversation has it.
 *  `afterSeq`: the newest item the conversation had when it was sent; only a later prompt confirms it. */
export interface Outgoing {
  id: string
  text: string
  images?: OutgoingImage[]
  files?: string[]
  attachments?: string[]
  sentAt: number
  afterSeq: number
  /** Its request is still on its way (after that, it waits for the conversation). */
  sending: boolean
  /** The prompt that confirmed it: it is the conversation's now, and that prompt confirms no other. */
  seq?: number
  /** Sent while the agent was working: it waits in the agent's queue, taken in after its current step (a tool
   *  call, or the reply it is writing), or at once with Send now. */
  queued?: boolean
  /** Held by the hub while the session showed a dialog: typed in once it has gone. */
  held?: boolean
  /** Its request failed (why, as the daemon or the browser said): not sent; shown with Retry. */
  failed?: string
  /** A command to the agent's CLI (`unechoed`), which its conversation may never record: it is not waited for
   *  there, and leaves once delivered. */
  unechoed?: boolean
}

/** What a waiting message looks like: on its way, in the agent's queue, sent and waiting for the
 *  conversation, waited for too long, not taken in (the session stopped working without it), or not sent
 *  at all (its request failed). */
export type OutgoingState = 'sending' | 'held' | 'queued' | 'waiting' | 'unconfirmed' | 'undelivered' | 'failed'

export interface ShownOutgoing extends Outgoing {
  state: OutgoingState
}

interface Outbox {
  /** Per session (`daemonId/sessionId`, as drafts are keyed), in the order sent. Not persisted: a
   *  reload shows the conversation as the daemon has it. */
  sent: Record<string, Outgoing[]>
  add: (key: string, text: string, afterSeq: number, queued?: boolean, attached?: OutgoingAttachments, unechoed?: boolean) => string
  settle: (key: string, id: string, held?: boolean) => void
  /** Its request failed: it stays, said so, until sent again or put away. */
  fail: (key: string, id: string, reason: string) => void
  /** Marks messages confirmed (by the prompt that did); once every one is, the session's are dropped. */
  confirm: (key: string, seqs: Map<string, number>) => void
  remove: (key: string, ids: string[]) => void
  /** The dialog has gone: what was held for it is typed in now, and waited for from now. */
  release: (key: string) => void
}

export const useOutbox = create<Outbox>()((set) => ({
  sent: {},
  add: (key, text, afterSeq, queued, attached, unechoed) => {
    const id = randomId()
    const entry: Outgoing = {
      id,
      text,
      ...(attached?.images?.length ? { images: attached.images } : {}),
      ...(attached?.files?.length ? { files: attached.files } : {}),
      ...(attached?.attachments?.length ? { attachments: attached.attachments } : {}),
      sentAt: Date.now(),
      afterSeq,
      sending: true,
      ...(queued ? { queued } : {}),
      ...(unechoed ? { unechoed } : {}),
    }
    set((s) => ({ sent: { ...s.sent, [key]: [...(s.sent[key] ?? []), entry] } }))
    return id
  },
  settle: (key, id, held) =>
    set((s) => ({
      sent: {
        ...s.sent,
        [key]: (s.sent[key] ?? []).map((m) => (m.id === id ? { ...m, sending: false, ...(held ? { held } : {}) } : m)),
      },
    })),
  fail: (key, id, reason) =>
    set((s) => ({
      sent: { ...s.sent, [key]: (s.sent[key] ?? []).map((m) => (m.id === id ? { ...m, sending: false, failed: reason } : m)) },
    })),
  confirm: (key, seqs) =>
    set((s) => {
      const list = (s.sent[key] ?? []).map((m) => (seqs.has(m.id) ? { ...m, seq: seqs.get(m.id) } : m))
      const sent = { ...s.sent, [key]: list }
      // Nothing left waiting: a message sent from now on waits for a prompt after all of these anyway.
      if (list.every((m) => m.seq !== undefined)) delete sent[key]
      return { sent }
    }),
  release: (key) =>
    set((s) => {
      const list = s.sent[key]
      if (!list?.some((m) => m.held)) return s
      const now = Date.now()
      return { sent: { ...s.sent, [key]: list.map((m) => (m.held ? { ...m, held: false, sentAt: now } : m)) } }
    }),
  remove: (key, ids) =>
    set((s) => {
      const left = (s.sent[key] ?? []).filter((m) => !ids.includes(m.id))
      const sent = { ...s.sent, [key]: left }
      if (left.every((m) => m.seq !== undefined)) delete sent[key] // nothing left waiting
      return { sent }
    }),
}))

/** Input its agent's CLI runs itself, which its conversation may never show: a slash command (Claude Code may write no
 *  prompt for a local one, only a `local_command` event; Codex writes none), or a line its prompt runs as a shell
 *  command (the session's `shell_prefixes`, as its runtime declares them). Told by the message itself, never by the
 *  agent. Only where the session confirms a typed message's Enter (`submit_checked`) is it let go once delivered:
 *  elsewhere nothing but its conversation tells, and it is waited for there as any message. */
export const isUnechoed = (text: string, shellPrefixes: readonly string[] = []) => {
  const start = text.trimStart()
  return isSlashCommand(text) || shellPrefixes.some((prefix) => prefix && start.startsWith(prefix))
}

/** Delivered, as far as anything will tell: its request went through (an Enter the agent did not take is said by
 *  the session's own `unsent`, which is why only a session with `submit_checked` marks it `unechoed`), and, if it waited in the agent's queue, the agent has stopped working since. For
 *  input the conversation may never show (`unechoed`): it leaves then, neither waited for nor said not sent. */
export const delivered = (message: Outgoing, working: boolean) =>
  !!message.unechoed && !message.sending && message.failed === undefined && !(message.queued && working)

// How a prompt may be recorded otherwise than typed: Claude Code wraps pasted text in tags (older versions
// kept only a placeholder for it), agents record image placeholders like `[Image]`, `[Image #1]` or `<image>`,
// and spacing changes.
const PASTED = /<\/?pasted_content\b[^>]*>/g
const PLACEHOLDER = /\[(?:Pasted text|Image)(?:\s*#\d+)?[^\]]*\]|<image>/gi
const keyOf = (text: string) => text.replace(PASTED, '').replace(/\s+/g, '')
const linesOf = (text: string) =>
  text
    .replace(PASTED, '')
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .map((line) => line.replace(/\s+/g, ''))
    .filter((line) => line.length > 0)

// Older quotes can contain a blank math strut. Only compare a cleaned copy of the outgoing
// quote line, never remove zero-width breaks inside text or use that copy for placeholders.
function candidate(message: Outgoing) {
  const key = keyOf(message.text)
  const clean = message.text.replace(/^>[ \t\u200b]+$/gm, '>')
  return {
    message,
    key,
    lines: linesOf(message.text),
    stripped: clean === message.text ? undefined : keyOf(clean),
    strippedLines: clean === message.text ? undefined : linesOf(clean),
    hasImages: Boolean(message.images?.length),
    hasFiles: Boolean(message.files?.length),
  }
}

export const newestSeq = (items: ConversationItem[] | undefined) => (items ?? []).reduce((max, i) => Math.max(max, i.seq), -1)

/** Reserve exact echoes across the whole batch before trying spacing, quote struts, attachments and finally
 *  paste placeholders. Equal sends wait in order. A relaxed match between distinct candidates
 *  cannot tell us which one went in. Each prompt stays claimed across conversation updates. */
export function confirmed(sent: Outgoing[], items: ConversationItem[]): Map<string, number> {
  const done = new Map<string, number>()
  const open = sent.filter((m) => m.seq === undefined && m.failed === undefined).map(candidate)
  if (!open.length) return done
  const used = new Set(sent.flatMap((m) => (m.seq === undefined ? [] : [m.seq])))
  // A conversation started again (/clear) has all its seqs below the old watermark.
  const newest = newestSeq(items)
  const after = (m: Outgoing) => (m.afterSeq > newest ? -1 : m.afterSeq)
  const prompts = items
    .filter((i) => i.kind === 'prompt' && open.some(({ message }) => i.seq > after(message)))
    .sort((a, b) => a.seq - b.seq)
    .map(({ seq, text, media, images }) => {
      const raw = text ?? ''
      const key = keyOf(raw)
      const bare = keyOf(raw.replace(PASTED, '').replace(PLACEHOLDER, ''))
      const hasMedia = Boolean(media?.length || images?.length)
      return { seq, raw, key, bare, hasMedia }
    })

  function claim(matches: (m: ReturnType<typeof candidate>, prompt: (typeof prompts)[number]) => boolean) {
    for (const prompt of prompts) {
      if (used.has(prompt.seq)) continue
      const eligible = open.filter((m) => !done.has(m.message.id) && prompt.seq > after(m.message) && matches(m, prompt))
      const first = eligible[0]?.message
      if (
        !first ||
        eligible.some(
          ({ message }) =>
            message.text !== first.text ||
            Boolean(message.images?.length) !== Boolean(first.images?.length) ||
            Boolean(message.files?.length) !== Boolean(first.files?.length),
        )
      )
        continue
      used.add(prompt.seq)
      done.set(first.id, prompt.seq)
    }
  }
  const plain = (m: ReturnType<typeof candidate>) => !m.hasImages && !m.hasFiles
  const hasNames = (m: ReturnType<typeof candidate>, raw: string) => (m.message.files ?? []).every((name) => raw.includes(name))
  claim((m, p) => plain(m) && m.message.text === p.raw)
  claim((m, p) => plain(m) && p.key.length > 0 && m.key === p.key)
  claim((m, p) => plain(m) && m.stripped === p.key && /[^>]/.test(p.key))
  claim((m, p) => plain(m) && p.bare.length < p.key.length && m.key.includes(p.bare))
  // Image-only prompts: media present with empty/placeholder text, or placeholder-only text ("[Image]", "<image>")
  claim((m, p) => m.hasImages && !m.hasFiles && !m.key && p.bare === '' && (p.hasMedia || p.key.length > 0))
  // Text + images: prompt carries media or an image placeholder alongside the sent text
  claim(
    (m, p) =>
      m.hasImages && m.key.length > 0 && (p.hasMedia || p.bare.length < p.key.length) && (p.bare === m.key || p.bare.endsWith(m.key)),
  )
  // File attachments (optionally with text or images): daemon pastes each file path ahead of the text
  claim((m, p) => m.hasFiles && hasNames(m, p.raw) && (!m.key || p.bare.endsWith(m.key)))
  // Fallback for image + text if an older agent recorded the text without media refs or placeholders
  claim((m, p) => m.hasImages && m.key.length > 0 && p.bare === m.key)

  // Coalesced prompts: when an agent merges multiple queued inputs (for example a teammate task/trigger
  // delivery plus an owner's queued reply, or two back-to-back owner messages) into one prompt item, confirm
  // each unconfirmed plain message that appears as a contiguous whole-line span inside that prompt.
  const findSpan = (haystack: readonly string[], needle: readonly string[], taken: readonly boolean[]) => {
    if (!needle.length || needle.length >= haystack.length) return -1
    outer: for (let i = 0; i <= haystack.length - needle.length; i++) {
      for (let j = 0; j < needle.length; j++) {
        if (taken[i + j] || haystack[i + j] !== needle[j]) continue outer
      }
      return i
    }
    return -1
  }
  for (const prompt of prompts) {
    if (used.has(prompt.seq)) continue
    const pLines = linesOf(prompt.raw)
    if (pLines.length < 2) continue
    const taken = new Array<boolean>(pLines.length).fill(false)
    for (const m of open) {
      if (done.has(m.message.id) || !plain(m) || prompt.seq <= after(m.message)) continue
      let start = findSpan(pLines, m.lines, taken)
      let len = m.lines.length
      if (start < 0 && m.strippedLines && /[^>]/.test(prompt.key)) {
        // Only allow stripped math-strut line matching when no distinct pending message matches the same span.
        const candidateStart = findSpan(pLines, m.strippedLines, taken)
        if (candidateStart >= 0) {
          const ambiguous = open.some(
            (other) =>
              !done.has(other.message.id) &&
              other.message.text !== m.message.text &&
              plain(other) &&
              prompt.seq > after(other.message) &&
              (findSpan(pLines, other.lines, taken) === candidateStart ||
                (other.strippedLines ? findSpan(pLines, other.strippedLines, taken) === candidateStart : false)),
          )
          if (!ambiguous) {
            start = candidateStart
            len = m.strippedLines.length
          }
        }
      }
      if (start < 0) continue
      for (let j = 0; j < len; j++) taken[start + j] = true
      done.set(m.message.id, prompt.seq)
    }
  }
  return done
}

/** `idleSince`: since when the session has not been working (null while it works); `atPrompt`: it shows a
 *  dialog now. Held for a dialog: waiting while it shows; once gone, it went in then (waited for from then). */
export const stateOf = (message: Outgoing, now: number, idleSince: number | null = null, atPrompt = false): OutgoingState => {
  if (message.failed !== undefined) return 'failed'
  if (message.sending) return 'sending'
  if (message.held && atPrompt) return 'held'
  if (idleSince !== null && now - Math.max(idleSince, message.sentAt) >= GRACE_MS) return 'undelivered'
  // Queued only while the agent works: once it stops, a message is in the conversation or about to be.
  if (message.queued && idleSince === null) return 'queued'
  return now - message.sentAt >= CONFIRM_MS ? 'unconfirmed' : 'waiting'
}

/** When each session's newest conversation (`Conversation.thread`) was first seen, by `daemonId/sessionId`. */
const threadsSeen = new Map<string, { thread: string; at: number }>()

/** The agent started another conversation, `thread` (Claude Code's /clear), told `at` (by a stream frame, or a read
 *  asked then): the slash commands sent before it was first seen went in (one of them started it), whether or not
 *  the new conversation shows them. No longer waited for. One sent since (a /model right after the /clear, before the
 *  conversation was read again) is still waited for. */
export function ranCommands(key: string, thread: string, at: number) {
  const seen = threadsSeen.get(key)
  const since = seen?.thread === thread ? seen.at : at
  if (seen?.thread !== thread) threadsSeen.set(key, { thread, at })
  const { sent, remove } = useOutbox.getState()
  const ran = (sent[key] ?? []).filter((m) => m.seq === undefined && m.failed === undefined && m.sentAt <= since && isSlashCommand(m.text))
  if (ran.length)
    remove(
      key,
      ran.map((m) => m.id),
    )
}
