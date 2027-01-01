import { ArrowDown, MessagesSquare } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Markdown } from '@/components/ui/markdown'
import { MarkdownLinkContext, type MarkdownLinkHandler, type MarkdownLinkTarget } from '@/components/ui/markdown-link'
import { threads } from '@/lib/api/conversation'
import type { ConversationItem } from '@/lib/api/types'
import type { ShownOutgoing } from '@/lib/outbox'
import { conversationMedia, nextReply } from '../model/gallery'

import { conversationEntries, entryKey, estimateEntry, type Entry } from '../model/entries'
import { conversationRows, type Row } from '../model/rows'
import { ConversationGallery } from './conversation-images'
import { type ConversationSource, ItemView, type QueuedOffer, OutgoingView, ToolRun, WaitingPrompt } from './conversation-items'
import { FilePreviewDialog } from './file-preview-dialog'
import { filePreviewKey, useFilePreviewStore } from '../file-preview-store'
import { NextStepCard } from './next-step-card'
import { TeamCardPart, TeamGroupRow, TeamPrompt } from './team-group'
import { groupHas, senderOf, teamKey } from '../model/team'
import { useTeamOpen } from '../team-open'
import { ink, look } from '@/components/ui/intents'
import { cn } from '@/lib/cn'
import { Banner } from '@/components/ui/banner'
import { EmptyState } from '@/components/ui/empty-state'
import { Spinner } from '@/components/ui/indicators'
import { useHoldSelection } from '@/components/ui/use-hold-selection'
import { TimeCard } from '@/components/ui/time-card'
import { TimeDivider } from '@/components/ui/time-divider'
import { VirtualRows, type VirtualRowsHandle } from '@/components/ui/virtual-rows'
import { fullTime, timeMarks, type Mark } from '../model/times'
import { useToday } from '../hooks/use-today'
import { getConversationOpened, getConversationScroll, setConversationOpened, setConversationScroll } from '@/lib/session-scroll'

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

/** Whether a row shows the item `seq` (a tool run: any of its calls; a team group's header none: its rows,
 *  open, do). */
const rowHas = (row: Row, seq: number) =>
  row.kind === 'team' ? false : row.kind === 'tools' ? row.items.some((t) => t.seq === seq) : row.item.seq === seq

const timerLabel = /^(?:\[\d\d:\d\d:\d\d\] )?\d[\dhms. ]* (?:timers?|cron(?: jobs?)?)(?: running)?$/i

function StatusLine({ text, spinning = false }: { text: string; spinning?: boolean }) {
  return (
    <li className={`${ink.codeMeta} flex items-center gap-2`}>
      {spinning ? <Spinner className="size-3 shrink-0" /> : <span aria-hidden className="size-3 shrink-0" />}
      <span className="min-w-0 truncate">{text}</span>
    </li>
  )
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
  onNearStart,
  loadingEarlier,
  sessionName,
  waiting = 'Not taken in yet',
  onSendAgain,
  queued,
  goal,
  backgroundTasks = [],
  streamingReply,
  working = false,
  loaded = true,
  onShowTerminal,
  scrollKey,

  onOpenFile,
}: {
  items: ConversationItem[]
  pending?: ShownOutgoing[]
  onDismiss?: (id: string) => void
  onResend?: (message: ShownOutgoing) => void
  onReply?: (text: string) => void
  source?: ConversationSource
  /** The item a search led to: scrolled to and outlined for a moment, shown whole. */
  focus?: number
  /** The reader is within a screen of the first item shown: what comes before it is read (`useOlderItems`). */
  onNearStart?: () => void
  loadingEarlier?: boolean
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
  goal?: string | null
  /** Running background tasks, timers, shells, or subagents read from the terminal's status area. */
  backgroundTasks?: string[]
  /** Live in-progress reply text streamed from the terminal before the transcript flushes it. */
  streamingReply?: string | null
  /** The agent is at work: a team group at the end is still going on. */
  working?: boolean
  /** Its items were read (an empty conversation then says so; while they load, nothing is said). */
  loaded?: boolean
  /** The session has a terminal too: an empty conversation offers it (an agent stuck on its start screen shows
   *  why there, a model picker or a sign-in error). */
  onShowTerminal?: () => void
  /** Open-tab key whose reading position is preserved across tab switches (omitted when not in tab mode). */
  scrollKey?: string

  /** Optional host handler for local file links (lets the session page dock the preview beside the whole pane). */
  onOpenFile?: (target: MarkdownLinkTarget) => void
}) {
  const scroller = useRef<HTMLDivElement>(null)
  const list = useRef<VirtualRowsHandle>(null)
  const [initialScroll] = useState(() => (scrollKey && focus === undefined ? getConversationScroll(scrollKey) : undefined))
  // `restoreTriggered`: jump has been dispatched once entries arrived; `restoring`: jump has not landed yet
  // (suppresses intermediate scroll events from overwriting the saved anchor).
  const restoreTriggered = useRef(!initialScroll)
  const restoring = useRef(Boolean(initialScroll))
  const [focused, setFocused] = useState<number | undefined>(undefined)
  const [behind, setBehind] = useState(false)
  const previewKey = source ? filePreviewKey(source.daemonId, source.sessionId) : ''
  const previewPath = useFilePreviewStore((s) => (previewKey ? (s.byKey[previewKey]?.path ?? null) : null))
  const openStoredFile = useFilePreviewStore((s) => s.open)
  const closeStoredFile = useFilePreviewStore((s) => s.close)
  const openFile = useCallback<MarkdownLinkHandler>(
    (target) => (onOpenFile ? onOpenFile(target) : previewKey ? openStoredFile(previewKey, target) : undefined),
    [onOpenFile, previewKey, openStoredFile],
  )
  const shown = useMemo(() => byItems(rowsOf, items, conversationRows), [items])
  // Days and pauses, worked out again only when the items change (or the day does: "Today" moves on).
  const today = useToday()
  const marks = useMemo(() => {
    const kept = marksOf.get(shown)
    if (kept?.today === today) return kept.marks
    const made = timeMarks(shown, new Date(today))
    marksOf.set(shown, { today, marks: made })
    return made
  }, [shown, today])
  // Team groups, closed unless the reader opened one here (kept per session on this device), or a search led
  // into it: that one opens in the same render the list is made in, so the jump lands once, on its row.
  // Keyed by the agent's conversation too (`threads`, read with the items): after a /clear, seqs start again.
  const groupPrefix = useMemo(() => {
    if (!source) return ''
    const session = `${source.daemonId}/${source.sessionId}`
    const thread = threads.get(session)
    return thread ? `${session}/${thread}/` : `${session}/`
  }, [source?.daemonId, source?.sessionId, items]) // eslint-disable-line react-hooks/exhaustive-deps -- `threads` is set as the items are read
  const openKeys = useTeamOpen((s) => s.open)
  const setGroupOpen = useTeamOpen((s) => s.set)
  const focusGroup = useMemo(() => {
    const row = focus === undefined ? undefined : shown.find((r) => r.kind === 'team' && groupHas(r.group, focus))
    return row?.kind === 'team' ? teamKey(row.group) : undefined
  }, [shown, focus])
  const [ledInto, setLedInto] = useState<string | undefined>(undefined)
  const forced = focusGroup !== undefined && ledInto !== `${focus}:${focusGroup}` ? focusGroup : undefined
  useEffect(() => {
    if (focusGroup === undefined) return
    setGroupOpen(groupPrefix + focusGroup, true) // kept open from now on: the reader may close it again
    setLedInto(`${focus}:${focusGroup}`)
  }, [focus, focusGroup, groupPrefix, setGroupOpen])
  const isOpen = useMemo(() => {
    const open = new Set(openKeys)
    return (key: string) => key === forced || open.has(groupPrefix + key)
  }, [openKeys, forced, groupPrefix])
  const entries = useMemo(
    () => conversationEntries(shown, marks, pending, !!earlier, isOpen, streamingReply),
    [shown, marks, pending, earlier, isOpen, streamingReply],
  )
  // Text selected while the phone's keyboard goes down (or comes up for Reply) stays under the finger.
  const { release, holding } = useHoldSelection(scroller)
  // What the reader opened (tool runs, long prompts), by row: preserved across virtualisation and open tab switches.
  const opened = useRef(new Set<string>(scrollKey ? getConversationOpened(scrollKey) : undefined))
  const toggle = useCallback(
    (key: string, open: boolean) => {
      if (open) opened.current.add(key)
      else opened.current.delete(key)
      if (scrollKey) setConversationOpened(scrollKey, opened.current)
    },
    [scrollKey],
  )
  const entriesRef = useRef(entries)
  useEffect(() => {
    entriesRef.current = entries
  }, [entries])

  // Restore a saved reading position for an open tab once its entries are loaded.
  useLayoutEffect(() => {
    if (!initialScroll || restoreTriggered.current || focus !== undefined || !entries.length) return
    restoreTriggered.current = true
    const done = () => {
      restoring.current = false
    }
    const idx = initialScroll.anchorKey ? entries.findIndex((e) => entryKey(e) === initialScroll.anchorKey) : -1
    if (idx >= 0) {
      list.current?.scrollToIndex(idx, 'start', initialScroll.anchorOffset ?? 0, done)
    } else if (scroller.current) {
      const max = Math.max(0, scroller.current.scrollHeight - scroller.current.clientHeight)
      scroller.current.scrollTop = Math.min(initialScroll.top, max)
      done()
    } else {
      done()
    }
    const newest = entryKey(entries[entries.length - 1]!)
    if (initialScroll.lastKey && newest !== initialScroll.lastKey) setBehind(true)
  }, [initialScroll, entries, focus])

  const saveScrollPosition = useCallback(() => {
    const el = scroller.current
    if (!el || !scrollKey || restoring.current || el.clientHeight <= 0) return
    const gap = Math.max(0, el.scrollHeight - el.clientHeight - el.scrollTop)
    if (gap <= BOTTOM_SLACK) {
      setConversationScroll(scrollKey, null)
      return
    }
    const listEntries = entriesRef.current
    const scrollerTop = el.getBoundingClientRect().top
    let anchorKey: string | undefined
    let anchorOffset = 0
    for (const node of el.querySelectorAll<HTMLElement>('[data-index]')) {
      const rect = node.getBoundingClientRect()
      if (rect.bottom > scrollerTop + 1) {
        const idx = Number(node.dataset.index)
        const entry = listEntries[idx]
        if (entry) {
          anchorKey = entryKey(entry)
          anchorOffset = Math.round(scrollerTop - rect.top)
        }
        break
      }
    }
    const lastKey = listEntries.length ? entryKey(listEntries[listEntries.length - 1]!) : undefined
    setConversationScroll(scrollKey, { top: el.scrollTop, anchorKey, anchorOffset, lastKey })
  }, [scrollKey])

  // Track the reader's scroll position while reading an open tab; at the bottom, clear so returning follows new items.
  useEffect(() => {
    const el = scroller.current
    if (!el || !scrollKey) return
    const onUserScrollIntent = () => {
      restoring.current = false
    }
    el.addEventListener('wheel', onUserScrollIntent, { passive: true })
    el.addEventListener('touchstart', onUserScrollIntent, { passive: true })
    el.addEventListener('pointerdown', onUserScrollIntent, { passive: true })
    el.addEventListener('scroll', saveScrollPosition, { passive: true })
    return () => {
      el.removeEventListener('wheel', onUserScrollIntent)
      el.removeEventListener('touchstart', onUserScrollIntent)
      el.removeEventListener('pointerdown', onUserScrollIntent)
      el.removeEventListener('scroll', saveScrollPosition)
    }
  }, [scrollKey, saveScrollPosition])

  // Refresh the saved anchor from the live DOM right before unmount (while layout geometry is still attached).
  useLayoutEffect(
    () => () => {
      if (scrollKey && !restoring.current && getConversationScroll(scrollKey)) saveScrollPosition()
    },
    [scrollKey, saveScrollPosition],
  )

  // Near the top, what comes before is asked for. A wheel or a finger too: a list shorter than its view (all
  // team groups closed) never scrolls. Not while a saved reading position is being restored.
  useEffect(() => {
    const el = scroller.current
    if (!el || !onNearStart) return
    const near = () => {
      if (!restoring.current && el.clientHeight > 0 && el.scrollTop < el.clientHeight) onNearStart()
    }
    const events = ['scroll', 'wheel', 'touchend'] as const
    for (const name of events) el.addEventListener(name, near, { passive: true })
    return () => {
      for (const name of events) el.removeEventListener(name, near)
    }
  }, [onNearStart])

  const prevContent = useRef({ items, pending: pending.length, hadItems: items.length > 0 })
  useLayoutEffect(() => {
    const prev = prevContent.current
    const changed = prev.items !== items || prev.pending !== pending.length
    const firstLoad = !prev.hadItems && items.length > 0
    // Only earlier ones joined at the top: nothing new below the reader.
    const onlyEarlier =
      prev.items !== items && prev.pending === pending.length && items.at(-1) === prev.items.at(-1) && items[0] !== prev.items[0]
    prevContent.current = { items, pending: pending.length, hadItems: prev.hadItems || items.length > 0 }
    if (restoring.current || (firstLoad && initialScroll) || (onlyEarlier && !firstLoad)) return
    if (focus === undefined && list.current && !list.current.followEnd(release) && (changed || !initialScroll)) {
      setBehind(true)
    }
  }, [items, pending.length, focus, release, initialScroll])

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

  const collapse = (key: string, bottom: number, keyboard: boolean) => {
    const el = scroller.current
    if (el)
      list.current?.scrollToIndex(
        entries.findIndex((entry) => entryKey(entry) === key),
        {
          bottom: bottom - el.getBoundingClientRect().top,
          onLand: keyboard ? () => el.querySelector<HTMLElement>(`[data-team-group="${key}"]`)?.focus({ preventScroll: true }) : undefined,
        },
      )
    setGroupOpen(groupPrefix + key, false)
  }

  // The view follows the end while the reader is there, not led here by a search, nor selecting.
  const following = useCallback(() => focus === undefined && !holding(), [focus, holding])
  const reachedEnd = useCallback(() => {
    if (restoring.current) return
    setBehind(false)
    if (scrollKey) setConversationScroll(scrollKey, null)
  }, [scrollKey])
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
    if (entry.kind === 'streaming')
      return (
        <div data-streaming-reply className="flex flex-col gap-1.5">
          <Markdown>{entry.text}</Markdown>
          <span role="status" className={`${ink.meta} flex items-center gap-1.5`}>
            <Spinner className="size-3 shrink-0" />
            <span>Streaming…</span>
          </span>
        </div>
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
    const next = entries[i + 1]
    const body = rowView(entry, key, mark, next)
    if (entry.group) {
      // An open group's row: a part of its card, the last one closing it.
      const last = next?.kind !== 'row' || next.group !== entry.group
      return (
        <TeamCardPart group={entry.group} last={last} collapse={collapse}>
          {body}
        </TeamCardPart>
      )
    }
    // A group's card stands a little apart from its neighbours (open, its last row closes it).
    const apart = row.kind === 'team' ? (isOpen(key) ? 'pt-1' : 'py-1') : undefined
    return <div className={cn('flex flex-col gap-3', apart)}>{body}</div>
  }
  // The side padding is each row's, not the scroller's: a pointer beside the text (a drag that runs past the
  // edge) is then over a row, and the selection ends at that row's line instead of the conversation's end.
  // `data-row-content`: where a row's content goes (its content box), for a check that measures against it.
  const padded = (i: number) => (
    <div data-row-content className="px-3">
      {render(i)}
    </div>
  )
  const rowView = (entry: Extract<Entry, { kind: 'row' }>, key: string, mark: Mark | null, next: Entry | undefined) => {
    const { row } = entry
    const rowIndex = shown.indexOf(row)
    const activeRow = working && rowIndex === shown.length - 1
    return (
      <>
        {mark ? <TimeDivider label={mark.label} day={mark.kind === 'day'} full={() => fullTime(mark.at)} /> : null}
        {row.kind === 'team' ? (
          <TeamGroupRow
            group={row.group}
            open={isOpen(key)}
            inProgress={working && row.group.atEnd}
            onToggle={(open) => setGroupOpen(groupPrefix + key, open)}
          />
        ) : row.kind === 'tools' ? (
          <ToolRun
            tools={row.items}
            source={source}
            trailingThinking={row.trailingThinking}
            active={activeRow}
            followingReply={next?.kind === 'row' && next.group === entry.group ? nextReply(next.row) : undefined}
            opened={opened.current.has(key)}
            onToggle={(open) => toggle(key, open)}
          />
        ) : row.kind === 'next' ? (
          <NextStepCard item={row.item} onReply={onReply} />
        ) : (
          <div
            data-seq={row.item.seq}
            data-time={(!mark && row.item.at) || undefined}
            data-time-side={row.item.kind === 'prompt' && !senderOf(row.item) ? 'end' : undefined}
          >
            {row.item.kind === 'prompt' && row.item.status === 'pending' ? (
              <WaitingPrompt item={row.item} waiting={waiting} onSendAgain={onSendAgain} />
            ) : senderOf(row.item) ? (
              <TeamPrompt
                item={row.item}
                focused={row.item.seq === focused}
                opened={opened.current.has(key)}
                onToggle={(open) => toggle(key, open)}
              />
            ) : (
              <ItemView
                item={row.item}
                source={source}
                focused={row.item.seq === focused}
                hideThinking={row.hideThinking}
                opened={opened.current.has(key)}
                onToggle={(open) => toggle(key, open)}
              />
            )}
          </div>
        )}
      </>
    )
  }

  // Every picture and video the conversation shows, shared ones too, in its order: one gallery (a tap on
  // any opens it there).
  const allMedia = useMemo(() => byItems(mediaOf, items, () => conversationMedia(shown)), [items, shown])
  const view = (
    <div className={`${look.surface} flex min-h-0 flex-1 flex-col overflow-hidden`}>
      <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
        <div
          ref={scroller}
          role="log"
          aria-label="Conversation"
          data-component="conversation"
          data-bounded // its items are kept to a bound (diagnostics measure growth without them)
          tabIndex={0}
          className={`${ink.body} relative min-h-0 flex-1 overflow-y-auto overscroll-y-contain`}
        >
          {entries.length === 0 && loaded ? (
            // None yet: a fresh agent before its first message (OpenCode makes its session only then), or one that
            // never had one. Calm, as a fresh Claude session looks: the first message fills it in.
            <div className="px-3 py-6">
              <EmptyState icon={<MessagesSquare />} title="No conversation yet">
                {onShowTerminal ? (
                  <Button variant="link" size="sm" onClick={onShowTerminal}>
                    Show terminal
                  </Button>
                ) : null}
              </EmptyState>
            </div>
          ) : null}
          <VirtualRows
            scroller={scroller}
            handle={list}
            count={entries.length}
            keyOf={keyOf}
            estimate={estimate}
            render={padded}
            keep={keep}
            atEnd={focus === undefined && !initialScroll}
            endSlack={BOTTOM_SLACK}
            follow={following}
            onReachEnd={reachedEnd}
          />
          <TimeCard scroller={scroller} describe={fullTime} />
        </div>
        {loadingEarlier ? (
          <div
            role="status"
            aria-label="Loading earlier messages"
            className="pointer-events-none absolute inset-x-0 top-2 flex justify-center"
          >
            <Spinner />
          </div>
        ) : null}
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
              if (scrollKey) setConversationScroll(scrollKey, null)
            }}
          >
            <ArrowDown /> New messages
          </Button>
        ) : null}
      </div>
      {goal || backgroundTasks.length ? (
        <div role="status" aria-label="Running in background" className={`${look.bar.top} shrink-0 px-3 py-2`}>
          <ul className="flex flex-col gap-1">
            {goal ? <StatusLine text={`Goal · ${goal}`} /> : null}
            {backgroundTasks.map((task) => (
              <StatusLine key={task} text={task} spinning={!timerLabel.test(task)} />
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  )
  return source ? (
    <MarkdownLinkContext.Provider value={openFile}>
      {onOpenFile ? (
        <ConversationGallery daemonId={source.daemonId} sessionId={source.sessionId} media={allMedia} items={items}>
          {view}
        </ConversationGallery>
      ) : (
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <ConversationGallery daemonId={source.daemonId} sessionId={source.sessionId} media={allMedia} items={items}>
            {view}
          </ConversationGallery>
          <FilePreviewDialog
            daemonId={source.daemonId}
            sessionId={source.sessionId}
            path={previewPath}
            onClose={() => previewKey && closeStoredFile(previewKey)}
          />
        </div>
      )}
    </MarkdownLinkContext.Provider>
  ) : (
    view
  )
}
