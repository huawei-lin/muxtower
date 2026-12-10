// The conversation's rows: an item (a prompt, a reply, a question or approval, a shared file), a run of tool
// calls, and the messages on their way (waiting to be taken in, or sent and not in it yet).
import { Clamp } from '@/components/ui/clamp'
import { Brain, CircleX, RotateCw, X } from 'lucide-react'
import { memo, useEffect, useMemo, useState, type ComponentProps, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Markdown } from '@/components/ui/markdown'
import { MarkdownImageContext, type MarkdownImageRenderer } from '@/components/ui/markdown-image'
import { inlineMarkdownImagePaths, localImagePath } from '@/components/ui/markdown-math'
import type { ConversationItem } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import type { ShownOutgoing } from '@/lib/outbox'
import { itemMedia, type GalleryMedia } from '../model/gallery'
import { replyPreview, stepsSummary, toolName, toolRunSummary, type StepRow } from '../model/rows'
import { ConversationImages, MediaThumb } from './conversation-images'
import { SharedFileItem } from './shared-file'
import { Chevron, Spinner } from '@/components/ui/indicators'
import { bubble, found, ink, look } from '@/components/ui/intents'

/** How long a message the agent has not taken in waits before it offers to be sent again. */
export const SEND_AGAIN_MS = 10 * 60_000

/** Where the conversation is read from, for the images and shared files its items show. */
export interface ConversationSource {
  daemonId: string
  sessionId: string
}

// A row is drawn again only when what it shows changed (items that did not keep their objects, `mergeItems`):
// a new item at the end of a long conversation does not parse every reply's Markdown again.
const sameSource = (a?: ConversationSource, b?: ConversationSource) =>
  a === b || (!!a && !!b && a.daemonId === b.daemonId && a.sessionId === b.sessionId)
const sameItem = (
  a: { item: ConversationItem; source?: ConversationSource; focused?: boolean; intermediate?: boolean; hideThinking?: boolean },
  b: typeof a,
) =>
  a.item === b.item &&
  a.focused === b.focused &&
  a.intermediate === b.intermediate &&
  a.hideThinking === b.hideThinking &&
  sameSource(a.source, b.source)
const sameRun = (a: { tools: ConversationItem[]; trailingThinking?: string; source?: ConversationSource; active?: boolean }, b: typeof a) =>
  a.tools.length === b.tools.length &&
  a.active === b.active &&
  a.trailingThinking === b.trailingThinking &&
  a.tools.every((t, i) => t === b.tools[i]) &&
  sameSource(a.source, b.source)

/** Whether the reader opened a row (a tool run, a long prompt's Show more), kept by the view: a row drawn
 *  again after it was scrolled far away opens as it was left. */
export interface Opened {
  opened?: boolean
  onToggle?: (open: boolean) => void
}

/** What these items show under them (`itemMedia`), each once, skipping local paths already rendered inline in Markdown. */
function Images({ source, items, skip }: { source?: ConversationSource; items: ConversationItem[]; skip?: ReadonlySet<string> }) {
  const media = useMemo(() => {
    const all = [...new Map(items.flatMap(itemMedia).map((m) => [m.key, m])).values()]
    if (!skip?.size) return all
    return all.filter((m) => !((m.from === 'file' || m.from === 'path') && skip.has(m.path)))
  }, [items, skip])
  return source ? <ConversationImages daemonId={source.daemonId} sessionId={source.sessionId} media={media} /> : null
}

/** A reply's Markdown with inline authenticated session images/videos, optional collapsed thought, and media below. */
function ReplyView({
  item,
  source,
  focused,
  hideThinking = false,
  opened,
  onToggle,
}: { item: ConversationItem; source?: ConversationSource; focused: boolean; hideThinking?: boolean } & Opened) {
  const text = item.text ?? ''
  const inlinePaths = useMemo(() => inlineMarkdownImagePaths(text), [text])
  const byPath = useMemo(() => {
    const map = new Map<string, GalleryMedia>()
    for (const m of itemMedia(item)) if (m.from === 'file' || m.from === 'path') map.set(m.path, m)
    return map
  }, [item])
  const renderImage = useMemo<MarkdownImageRenderer | null>(() => {
    if (!source || !byPath.size) return null
    return ({ src }) => {
      const path = localImagePath(src)
      const matched = path ? byPath.get(path) : undefined
      return matched ? <MediaThumb daemonId={source.daemonId} sessionId={source.sessionId} media={matched} /> : null
    }
  }, [source, byPath])
  return (
    <div className={cn('flex flex-col gap-2', found(focused))}>
      {!hideThinking && item.thinking ? <ThinkingView text={item.thinking} opened={opened} onToggle={onToggle} /> : null}
      <MarkdownImageContext.Provider value={renderImage}>
        <Markdown>{text}</Markdown>
      </MarkdownImageContext.Provider>
      <Images source={source} items={[item]} skip={source ? inlinePaths : undefined} />
    </div>
  )
}

/** A run of tool calls as one line ("Ran 4 commands (2 failed)", or a single call's own description)
 *  that stays collapsed by default (even while working) and opens only when the reader clicks it. */
export const ToolRun = memo(function ToolRun({
  tools,
  trailingThinking,
  source,
  active = false,
  opened = false,
  onToggle,
}: { tools: ConversationItem[]; trailingThinking?: string; source?: ConversationSource; active?: boolean } & Opened) {
  const [open, setOpen] = useState(opened)
  const summary = toolRunSummary(tools)
  const spinning = active || summary.running
  const hasThinking = Boolean(trailingThinking) || tools.some((t) => Boolean(t.thinking))
  return (
    <div>
      <Button
        variant="plain"
        aria-expanded={open}
        onClick={() => {
          const next = !open
          setOpen(next)
          onToggle?.(next)
        }}
        className={`${ink.quietAction} flex max-w-full items-start gap-1.5 text-left`}
      >
        {spinning ? <Spinner className="mt-0.5" /> : hasThinking ? <Brain className="mt-0.5 size-3.5 shrink-0" aria-hidden /> : null}
        <span className="min-w-0">
          {summary.text}
          {summary.failed ? <span className={ink.danger}> ({summary.failed} failed)</span> : null}
        </span>
        <Chevron open={open} className="mt-0.5 size-4" />
      </Button>
      {open ? (
        <ul className={`${look.rule.left} mt-2 flex flex-col gap-2 pl-3`}>
          {tools.map((tool) => (
            <li key={tool.seq} className="flex flex-col gap-1">
              {tool.thinking ? (
                <div className={`${ink.quiet} pb-1`}>
                  <Markdown>{tool.thinking}</Markdown>
                </div>
              ) : null}
              <p className={`${ink.meta} flex items-center gap-1.5`}>
                {tool.status === 'running' ? <Spinner className="size-3.5" label="Running" /> : null}
                {tool.status === 'error' ? <CircleX className={`${ink.danger} size-3.5`} aria-label="Failed" /> : null}
                <span className={ink.strong}>{toolName(tool)}</span>
                {tool.description ? <span className="min-w-0 truncate">{tool.description}</span> : null}
              </p>
              {tool.text ? (
                <pre className={`${look.output} max-h-40 overflow-auto px-2 py-1 break-all whitespace-pre-wrap`}>{tool.text}</pre>
              ) : null}
            </li>
          ))}
          {trailingThinking ? (
            <li className={`${ink.quiet} pt-1`}>
              <Markdown>{trailingThinking}</Markdown>
            </li>
          ) : null}
        </ul>
      ) : null}
      <div className="mt-2 empty:hidden">
        <Images source={source} items={tools} />
      </div>
    </div>
  )
}, sameRun)

/** Multi-step intermediate work (tool runs, mid-turn updates, and absorbed reasoning) collapsed into one
 *  quiet summary line; stays collapsed by default (even while working) and opens on click or search hit. */
export const WorkSteps = memo(function WorkSteps({
  rows,
  source,
  active = false,
  focusedSeq,
  opened = false,
  onToggle,
}: { rows: StepRow[]; source?: ConversationSource; active?: boolean; focusedSeq?: number } & Opened) {
  const hasFocus =
    focusedSeq !== undefined &&
    rows.some((r) => (r.kind === 'tools' ? r.items.some((t) => t.seq === focusedSeq) : r.kind === 'item' && r.item.seq === focusedSeq))
  const [open, setOpen] = useState(opened)
  const expanded = hasFocus || open
  const summary = stepsSummary(rows)
  const spinning = active || summary.running
  const hasThinking = rows.some(
    (r) =>
      r.kind === 'thinking' ||
      (r.kind === 'tools' ? r.items.some((t) => Boolean(t.thinking)) : r.kind === 'item' && Boolean(r.item.thinking)),
  )
  const allItems = useMemo(() => rows.flatMap((r) => (r.kind === 'tools' ? r.items : r.kind === 'item' ? [r.item] : [])), [rows])
  return (
    <div>
      <Button
        variant="plain"
        aria-expanded={expanded}
        onClick={() => {
          const next = !expanded
          setOpen(next)
          onToggle?.(next)
        }}
        className={`${ink.quietAction} flex max-w-full items-start gap-1.5 text-left`}
      >
        {spinning ? <Spinner className="mt-0.5" /> : hasThinking ? <Brain className="mt-0.5 size-3.5 shrink-0" aria-hidden /> : null}
        <span className="min-w-0">
          {summary.text}
          {summary.failed ? <span className={ink.danger}> ({summary.failed} failed)</span> : null}
        </span>
        <Chevron open={expanded} className="mt-0.5 size-4" />
      </Button>
      {expanded ? (
        <div className={`${look.rule.left} mt-2 flex flex-col gap-3 pl-3`}>
          {rows.map((row, idx) =>
            row.kind === 'tools' ? (
              <ToolRun key={`t${row.items[0]?.seq ?? idx}`} tools={row.items} source={source} />
            ) : row.kind === 'item' ? (
              <div key={row.item.seq} data-seq={row.item.seq}>
                <ItemView item={row.item} source={source} focused={row.item.seq === focusedSeq} />
              </div>
            ) : row.kind === 'thinking' ? (
              <ThinkingView key={`k${row.seq}`} text={row.text} />
            ) : null,
          )}
        </div>
      ) : (
        <div className="mt-2 empty:hidden">
          <Images source={source} items={allItems} />
        </div>
      )}
    </div>
  )
})

/** An agent's reasoning/thought process: collapsed by default so only the final reply stays visible. */
function ThinkingView({ text, opened, onToggle }: { text: string } & Opened) {
  const [open, setOpen] = useState(!!opened)
  return (
    <div>
      <Button
        variant="plain"
        aria-expanded={open}
        onClick={() => {
          setOpen(!open)
          onToggle?.(!open)
        }}
        className={`${ink.quietAction} flex max-w-full items-start gap-1.5 text-left`}
      >
        <Brain className="mt-0.5 size-3.5 shrink-0" aria-hidden />
        <span>Thought</span>
        <Chevron open={open} className="mt-0.5 size-4" />
      </Button>
      {open ? (
        <div className={`${look.rule.left} ${ink.quiet} mt-2 pl-3`}>
          <Markdown>{text}</Markdown>
        </div>
      ) : null}
    </div>
  )
}

/** A mid-turn progress reply: shown live while the agent works, then folded into one quiet line once the
 *  turn's final reply arrives, unless focused by a search or opened by the reader. */
function FoldedReply({
  item,
  source,
  focused,
  opened,
  onToggle,
}: { item: ConversationItem; source?: ConversationSource; focused: boolean } & Opened) {
  const [open, setOpen] = useState(focused || !!opened)
  const expanded = focused || open
  return (
    <div className={found(focused)}>
      <Button
        variant="plain"
        aria-expanded={expanded}
        onClick={() => {
          const next = !expanded
          setOpen(next)
          onToggle?.(next)
        }}
        className={`${ink.quietAction} flex max-w-full items-start gap-1.5 text-left`}
      >
        <span className="min-w-0 truncate">{replyPreview(item.text)}</span>
        <Chevron open={expanded} className="mt-0.5 size-4" />
      </Button>
      {expanded ? (
        <div className={`${look.rule.left} mt-2 pl-3`}>
          <ReplyView item={item} source={source} focused={false} />
        </div>
      ) : null}
    </div>
  )
}

export const ItemView = memo(function ItemView({
  item,
  source,
  focused = false,
  intermediate = false,
  hideThinking = false,
  opened = false,
  onToggle,
}: {
  item: ConversationItem
  source?: ConversationSource
  focused?: boolean
  intermediate?: boolean
  hideThinking?: boolean
} & Opened) {
  if (item.kind === 'prompt')
    return (
      <div className="flex flex-col items-end gap-2">
        {item.text ? (
          <div className={bubble({ state: 'prompt', focused })}>
            <Clamp key={String(focused)} open={focused || opened} onToggle={onToggle}>
              {item.text}
            </Clamp>
          </div>
        ) : null}
        <Images source={source} items={[item]} />
      </div>
    )
  if (item.kind === 'reply') {
    if (intermediate) return <FoldedReply item={item} source={source} focused={focused} opened={opened} onToggle={onToggle} />
    return <ReplyView item={item} source={source} focused={focused} hideThinking={hideThinking} opened={opened} onToggle={onToggle} />
  }
  if (item.kind === 'shared' && item.shared)
    return (
      <div className={found(focused)}>
        <SharedFileItem item={item} source={source} />
      </div>
    )
  const label = item.kind === 'question' ? 'Question' : (item.tool_name ?? 'Approval')
  return (
    <div className={`${look.alertCard} ${ink.body} px-3 py-2`}>
      <p className={ink.strong}>
        {label} · <span className={ink.quiet}>{item.status}</span>
      </p>
      {item.text ? <pre className={`${ink.codeSmall} mt-1 whitespace-pre-wrap`}>{item.text}</pre> : null}
    </div>
  )
}, sameItem)

/** A message the conversation does not have yet: its bubble, and under it the line about it. On a touch screen
 *  8 px apart: the line's small buttons (Send now, Resend) reach 8 px past their edges there (`SMALL_HIT`), and
 *  must not reach the bubble (its Show more). */
function SentColumn(props: ComponentProps<'div'>) {
  return <div className="flex flex-col items-end gap-1 pointer-coarse:gap-2" {...props} />
}

/** A message the conversation has that the agent has not taken in yet (a `pending` prompt): faded, with
 *  where it waits (`waiting`: the Claude app's Deliver, for a session open there); a while on, still not
 *  taken in (denied there, or the dialog put away), it offers to be sent again. */
export function WaitingPrompt({
  item,
  waiting,
  onSendAgain,
}: {
  item: ConversationItem
  waiting: string
  onSendAgain?: (text: string) => void
}) {
  const [seen] = useState(() => Date.now())
  const since = item.at ? Date.parse(item.at) : seen
  const [late, setLate] = useState(() => Date.now() - since >= SEND_AGAIN_MS)
  useEffect(() => {
    if (late) return
    const timer = setTimeout(() => setLate(true), Math.max(0, since + SEND_AGAIN_MS - Date.now()))
    return () => clearTimeout(timer)
  }, [late, since])
  return (
    <SentColumn data-waiting>
      <div className={bubble({ state: 'pending' })}>
        <Clamp>{item.text}</Clamp>
      </div>
      <p className={cn('flex flex-wrap items-center justify-end gap-x-1', ink.meta)}>
        <span>{waiting}</span>
        {late && onSendAgain ? (
          <Button size="xs" variant="ghost" onClick={() => onSendAgain(item.text ?? '')}>
            <RotateCw aria-hidden /> Not delivered? Send again
          </Button>
        ) : null}
      </p>
    </SentColumn>
  )
}

const OUTGOING_LABEL: Record<ShownOutgoing['state'], string> = {
  sending: 'Sending',
  held: 'Waiting · goes in when the session is back at its prompt',
  queued: 'Queued · goes in after the agent’s current step',
  waiting: 'Sent',
  unconfirmed: 'Sent, not in the conversation yet',
  undelivered: 'Not delivered',
  failed: 'Not sent',
}

/** What a queued message offers: sending it in now (`action`), more about that (`detail`, a line under
 *  it), and what came of it (`note`, in its label's place). */
export interface QueuedOffer {
  note: string | null
  action: ReactNode
  detail?: ReactNode
}

/** A message sent that the conversation does not have yet: a prompt, faded until it does. Queued while the
 *  agent works (`queued`: what can be done about it); one it did not take in (it stopped working without it) can be sent again; one either way
 *  not in the conversation can be put away (its text stays readable until then). */
export function OutgoingView({
  message,
  onDismiss,
  onResend,
  sessionName,
  queued,
}: {
  message: ShownOutgoing
  sessionName?: string
  queued?: QueuedOffer
  onDismiss?: (id: string) => void
  onResend?: (message: ShownOutgoing) => void
}) {
  const stuck = message.state === 'unconfirmed' || message.state === 'undelivered' || message.state === 'failed'
  const failed = message.state === 'failed'
  const offer = message.state === 'queued' ? queued : undefined
  return (
    <SentColumn data-outgoing={message.state}>
      <div className={bubble({ state: message.state === 'undelivered' || failed ? 'undelivered' : 'pending' })}>
        <Clamp>{message.text}</Clamp>
      </div>
      <p
        role={failed ? 'alert' : offer?.note ? 'status' : undefined}
        className={cn(
          'flex flex-wrap items-center justify-end gap-1',
          failed ? ink.noteDanger : message.state === 'undelivered' || offer?.note ? ink.noteWarning : ink.meta,
        )}
      >
        {message.state === 'sending' ? <Spinner className="size-3" /> : null}
        {failed && message.failed
          ? `Not sent: ${message.failed}`
          : message.state === 'held' && sessionName
            ? `Waiting · goes in when ${sessionName} is back at its prompt`
            : (offer?.note ?? OUTGOING_LABEL[message.state])}
        {offer?.action}
        {(message.state === 'undelivered' || failed) && onResend ? (
          <Button size="xs" variant="ghost" onClick={() => onResend(message)}>
            <RotateCw aria-hidden /> {failed ? 'Retry' : 'Resend'}
          </Button>
        ) : null}
        {stuck && onDismiss ? (
          <Button variant="ghost" size="icon-xs" aria-label="Dismiss" onClick={() => onDismiss(message.id)}>
            <X aria-hidden />
          </Button>
        ) : null}
      </p>
      {offer?.detail ? <div className="text-right">{offer.detail}</div> : null}
    </SentColumn>
  )
}
