import { ArrowDown } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import type { ConversationItem } from '@/lib/api/types'
import type { ShownOutgoing } from '@/lib/outbox'
import { conversationMedia } from '../model/gallery'
import { conversationEntries, entryKey, estimateEntry } from '../model/entries'
import { collapseIntermediateSteps, conversationRows, intermediateReplies, type Row, type StepRow } from '../model/rows'
import { ConversationGallery } from './conversation-images'
import { type ConversationSource, ItemView, type QueuedOffer, OutgoingView, ToolRun, WaitingPrompt, WorkSteps } from './conversation-items'
import { NextStepCard } from './next-step-card'
import { ink, look } from '@/components/ui/intents'
import { Banner } from '@/components/ui/banner'
import { useHoldSelection } from '@/components/ui/use-hold-selection'
import { TimeCard } from '@/components/ui/time-card'
import { TimeDivider } from '@/components/ui/time-divider'
import { VirtualRows, type VirtualRowsHandle } from '@/components/ui/virtual-rows'
import { fullTime, timeMarks } from '../model/times'
import { useToday } from '../hooks/use-today'

const BOTTOM_SLACK = 24
const FOUND_MS = 2500 // how long the item a search led to stays outlined

export { SEND_AGAIN_MS, type ConversationSource } from './conversation-items'
// What the view works out from a conversation's items, kept by the items' array (the query keeps it while
// nothing changes): a conversation opened again does not work it out again over its 400 items.
const rowsOf = new WeakMap<ConversationItem[], Row[]>()
const marksOf = new WeakMap<Row[], { today: string; marks: ReturnType<typeof timeMarks> }>()
const mediaOf = new WeakMap<ConversationItem[], ReturnType<typeof conversationMedia>>()
function byItems<T>(cache: WeakMap<ConversationItem[], T>, items: ConversationItem[], make: (items: ConversationItem[]) => T): T {
  let made = cache.get(items)
  if (made === undefined) cache.set(items, (made = make(items)))
  return made
}

/** Whether a row shows the item `seq` (a tool run or collapsed step group: any of its items). */
function rowHas(row: Row | StepRow, seq: number): boolean {
  if (row.kind === 'thinking') return false
  if (row.kind === 'tools') return row.items.some((t) => t.seq === seq)
  if (row.kind === 'steps') return row.rows.some((r) => rowHas(r, seq))
  return row.item.seq === seq
}

/** The conversation as readable text: prompts, replies, folded tool runs, prompts to answer, then what
 *  was sent and is not in it yet (`pending`), or else the next step the agent offers (`onReply` sends a
 *  pick). The images items show come from `source`, under them. Follows new items while at the bottom;
 *  holds still while the reader is scrolled up. */
export function ConversationView({
  items,
  pending = [],
  onDismiss,
  onResend,
  onReply,
  source,
  focus,
  earlier,
  sessionName,
  waiting = 'Not taken in yet',
  onSendAgain,
  queued,
  working = false,
}: {
  items: ConversationItem[]
  pending?: ShownOutgoing[]
  onDismiss?: (id: string) => void
  onResend?: (message: ShownOutgoing) => void
  onReply?: (text: string) => void
  source?: ConversationSource
  /** The item a search led to: scrolled to and outlined for a moment, shown whole. */
  focus?: number
  /** Showing an earlier part (from `focus` on), not the latest: what takes it back to the latest. */
  earlier?: () => void
  /** Said of a message held while the session shows a dialog. */
  sessionName?: string
  /** Said under a message the agent has not taken in yet (a `pending` prompt). */
  waiting?: string
  /** Sends a message that was not taken in again. */
  onSendAgain?: (text: string) => void
  /** What the queued messages offer, under the last of them: they go in together. */
  queued?: QueuedOffer
  /** Whether the agent is actively working on the latest turn (shows a spinner on trailing work without expanding). */
  working?: boolean
}) {
  const scroller = useRef<HTMLDivElement>(null)
  const list = useRef<VirtualRowsHandle>(null)
  const [focused, setFocused] = useState<number | undefined>(undefined)
  const [behind, setBehind] = useState(false)
  const shown = useMemo(() => byItems(rowsOf, items, (all) => collapseIntermediateSteps(conversationRows(all))), [items])
  const intermediate = useMemo(() => intermediateReplies(shown), [shown])
  // Days and pauses, worked out again only when the items change (or the day does: "Today" moves on).
  const today = useToday()
  const marks = useMemo(() => {
    const kept = marksOf.get(shown)
    if (kept?.today === today) return kept.marks
    const made = timeMarks(shown, new Date(today))
    marksOf.set(shown, { today, marks: made })
    return made
  }, [shown, today])
  const entries = useMemo(() => conversationEntries(shown, marks, pending, !!earlier), [shown, marks, pending, earlier])
  // Text selected while the phone's keyboard goes down (or comes up for Reply) stays under the finger.
  const { release, holding } = useHoldSelection(scroller)
  // What the reader opened (tool runs, long prompts), by row: a row drawn again opens as it was left.
  const opened = useRef(new Set<string>())
  const toggle = useCallback((key: string, open: boolean) => void (open ? opened.current.add(key) : opened.current.delete(key)), [])

  useLayoutEffect(() => {
    if (focus === undefined && list.current && !list.current.followEnd(release)) setBehind(true)
  }, [items, pending.length, focus, release])

  // Led here by a search: to its item (drawn first, if it was not), outlined for a moment.
  const focusAt = focus === undefined ? -1 : entries.findIndex((e) => e.kind === 'row' && rowHas(e.row, focus))
  const hasFocus = focusAt >= 0
  useEffect(() => {
    if (!hasFocus) return
    setFocused(focus)
    const done = setTimeout(() => setFocused(undefined), FOUND_MS)
    return () => clearTimeout(done)
  }, [focus, hasFocus])
  useEffect(() => {
    if (focusAt >= 0) list.current?.scrollToIndex(focusAt, 'center')
  }, [focus, focusAt >= 0]) // eslint-disable-line react-hooks/exhaustive-deps -- once per search, not as items come
  const keep = useMemo(() => (focusAt >= 0 && focused !== undefined ? [focusAt] : undefined), [focusAt, focused])

  // The view follows the end while the reader is there, not led here by a search, nor selecting.
  const following = useCallback(() => focus === undefined && !holding(), [focus, holding])
  const reachedEnd = useCallback(() => setBehind(false), [])
  const keyOf = useCallback((i: number) => entryKey(entries[i]!), [entries])
  const estimate = useCallback((i: number) => estimateEntry(entries[i]!), [entries])
  const lastQueued = pending.findLast((m) => m.state === 'queued')?.id
  const render = (i: number) => {
    const entry = entries[i]!
    if (entry.kind === 'earlier')
      return (
        <Banner
          tone="info"
          action={
            <Button size="sm" variant="ghost" onClick={earlier}>
              Back to the latest
            </Button>
          }
        >
          An earlier part of the conversation, from what was found.
        </Banner>
      )
    if (entry.kind === 'outgoing')
      return (
        <OutgoingView
          message={entry.message}
          onDismiss={onDismiss}
          onResend={onResend}
          sessionName={sessionName}
          queued={entry.message.id === lastQueued ? queued : undefined}
        />
      )
    const { row, mark } = entry
    const key = entryKey(entry)
    const rowIndex = shown.indexOf(row)
    const activeRow = working && rowIndex === shown.length - 1
    return (
      <div className="flex flex-col gap-3">
        {mark ? <TimeDivider label={mark.label} day={mark.kind === 'day'} full={() => fullTime(mark.at)} /> : null}
        {row.kind === 'steps' ? (
          <WorkSteps
            rows={row.rows}
            source={source}
            active={activeRow}
            focusedSeq={focused}
            opened={opened.current.has(key)}
            onToggle={(open) => toggle(key, open)}
          />
        ) : row.kind === 'tools' ? (
          <ToolRun
            tools={row.items}
            trailingThinking={row.trailingThinking}
            source={source}
            active={activeRow}
            opened={opened.current.has(key)}
            onToggle={(open) => toggle(key, open)}
          />
        ) : row.kind === 'next' ? (
          <NextStepCard item={row.item} onReply={onReply} />
        ) : (
          <div
            data-seq={row.item.seq}
            data-time={(!mark && row.item.at) || undefined}
            data-time-side={row.item.kind === 'prompt' ? 'end' : undefined}
          >
            {row.item.kind === 'prompt' && row.item.status === 'pending' ? (
              <WaitingPrompt item={row.item} waiting={waiting} onSendAgain={onSendAgain} />
            ) : (
              <ItemView
                item={row.item}
                source={source}
                focused={row.item.seq === focused}
                intermediate={intermediate.has(rowIndex)}
                hideThinking={row.hideThinking}
                opened={opened.current.has(key)}
                onToggle={(open) => toggle(key, open)}
              />
            )}
          </div>
        )}
      </div>
    )
  }

  // Every picture and video the conversation shows, shared ones too, in its order: one gallery (a tap on
  // any opens it there).
  const allMedia = useMemo(() => byItems(mediaOf, items, conversationMedia), [items])
  const view = (
    <div className={`${look.surface} relative flex min-h-0 flex-1 flex-col overflow-hidden`}>
      <div
        ref={scroller}
        role="log"
        aria-label="Conversation"
        data-component="conversation"
        data-bounded // its items are kept to a bound (diagnostics measure growth without them)
        tabIndex={0}
        className={`${ink.body} relative min-h-0 flex-1 overflow-y-auto overscroll-y-contain px-3`}
      >
        {entries.length === 0 ? <p className={`${ink.quiet} py-3`}>No messages yet.</p> : null}
        <VirtualRows
          scroller={scroller}
          handle={list}
          count={entries.length}
          keyOf={keyOf}
          estimate={estimate}
          render={render}
          keep={keep}
          atEnd={focus === undefined}
          endSlack={BOTTOM_SLACK}
          follow={following}
          onReachEnd={reachedEnd}
        />
        <TimeCard scroller={scroller} describe={fullTime} />
      </div>
      {behind ? (
        <Button
          size="sm"
          variant="secondary"
          floating
          className="absolute right-3 bottom-3"
          onClick={() => {
            release()
            list.current?.scrollToEnd()
            setBehind(false)
          }}
        >
          <ArrowDown /> New messages
        </Button>
      ) : null}
    </div>
  )
  return source ? (
    <ConversationGallery daemonId={source.daemonId} sessionId={source.sessionId} media={allMedia}>
      {view}
    </ConversationGallery>
  ) : (
    view
  )
}
