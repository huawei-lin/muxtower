// The conversation's rows: an item (a prompt, a reply, a question or approval, a shared file), a run of tool
// calls, and the messages on their way (waiting to be taken in, or sent and not in it yet).
import { Clamp } from '@/components/ui/clamp'
import { ArrowRightLeft, Brain, CircleX, RotateCw, TriangleAlert, X } from 'lucide-react'
import { memo, useEffect, useMemo, useState, type ComponentProps, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Divider } from '@/components/ui/divider'
import { Markdown } from '@/components/ui/markdown'
import { MarkdownImageContext, inlineMarkdownImagePaths, localImagePath, type MarkdownImageRenderer } from '@/components/ui/markdown-image'
import type { ConversationItem } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import type { ShownOutgoing } from '@/lib/outbox'
import { useObjectUrl } from '@/lib/use-object-url'

import { rowMedia, itemMedia, mediaPathMatches, sameMediaPath, type GalleryMedia } from '../model/gallery'
import { toolName, toolRunSummary } from '../model/rows'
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
const sameItem = (a: { item: ConversationItem; source?: ConversationSource; focused?: boolean; hideThinking?: boolean }, b: typeof a) =>
  a.item === b.item && a.focused === b.focused && a.hideThinking === b.hideThinking && sameSource(a.source, b.source)
const sameRun = (
  a: {
    tools: ConversationItem[]
    trailingThinking?: string
    source?: ConversationSource
    active?: boolean
    followingReply?: ConversationItem
  },
  b: typeof a,
) =>
  a.tools.length === b.tools.length &&
  a.active === b.active &&
  a.trailingThinking === b.trailingThinking &&
  a.tools.every((t, i) => t === b.tools[i]) &&
  sameSource(a.source, b.source) &&
  a.followingReply === b.followingReply

/** Whether the reader opened a row (a tool run, a long prompt's Show more), kept by the view: a row drawn
 *  again after it was scrolled far away opens as it was left. */
export interface Opened {
  opened?: boolean
  onToggle?: (open: boolean) => void
}

/** What these items show (`itemMedia`), deduplicated, skipping local paths already rendered inline in Markdown
 *  or on the immediately following reply. */
function Images({
  source,
  items,
  skip,
  followingReply,
  compact = false,
  align = 'start',
}: {
  source?: ConversationSource
  items: ConversationItem[]
  skip?: ReadonlySet<string>
  followingReply?: ConversationItem
  compact?: boolean
  align?: 'start' | 'end'
}) {
  const media = useMemo(() => {
    const list = rowMedia(items, followingReply)
    return skip?.size ? list.filter((m) => (m.from !== 'file' && m.from !== 'path') || !mediaPathMatches(m.path, skip)) : list
  }, [items, followingReply, skip])
  return source ? (
    <ConversationImages daemonId={source.daemonId} sessionId={source.sessionId} media={media} compact={compact} align={align} />
  ) : null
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
  const fileMedia = useMemo(
    () => rowMedia([item]).filter((m): m is Extract<GalleryMedia, { from: 'file' | 'path' }> => m.from === 'file' || m.from === 'path'),
    [item],
  )
  const renderImage = useMemo<MarkdownImageRenderer | null>(() => {
    if (!source || !fileMedia.length) return null
    return ({ src }) => {
      const path = localImagePath(src)
      const matched = path ? fileMedia.find((m) => sameMediaPath(m.path, path)) : undefined
      return matched ? <MediaThumb daemonId={source.daemonId} sessionId={source.sessionId} media={matched} /> : null
    }
  }, [source, fileMedia])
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
  followingReply,
  opened = false,
  onToggle,
}: {
  tools: ConversationItem[]
  trailingThinking?: string
  source?: ConversationSource
  active?: boolean
  followingReply?: ConversationItem
} & Opened) {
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
        <Images source={source} items={tools} followingReply={followingReply} />
      </div>
    </div>
  )
}, sameRun)

/** An agent's reasoning/thought process: collapsed by default so replies stay readable. */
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

/** A prompt can contain only line breaks, control characters or invisible formatting marks. */
function visiblePrompt(text?: string | null) {
  return text && /[^\s\p{Cf}\p{Cc}]/u.test(text) ? text : null
}

function SwitchDivider({ item, opened = false, onToggle }: { item: ConversationItem } & Opened) {
  const [open, setOpen] = useState(opened)
  const sw = item.switch
  if (!sw) return null
  const syncing = sw.status === 'syncing'
  const failed = sw.status === 'failed'
  const pendingWake = sw.status === 'pending_wake'
  const statusLabel = syncing
    ? 'Syncing context…'
    : failed
      ? 'Context sync failed'
      : pendingWake
        ? 'Will sync on wake'
        : sw.mode === 'delta'
          ? 'Resumed · delta synced'
          : sw.mode === 'none'
            ? 'Switched'
            : 'Context synced'
  const detail = failed ? (sw.error ?? sw.summary) : sw.summary
  const toggle = () => {
    const next = !open
    setOpen(next)
    onToggle?.(next)
  }
  return (
    <div className="my-2 flex flex-col items-center gap-1.5" data-switch-divider>
      <div className="flex w-full items-center gap-3">
        <Divider className="flex-1" />
        <Button type="button" size="xs" variant="ghost" onClick={detail ? toggle : undefined} disabled={!detail}>
          {syncing ? (
            <Spinner className="size-3 shrink-0" />
          ) : failed ? (
            <TriangleAlert aria-hidden className={cn('size-3 shrink-0', ink.danger)} />
          ) : (
            <ArrowRightLeft aria-hidden className="size-3 shrink-0" />
          )}
          <span className={ink.strong}>
            {sw.from_label} → {sw.to_label}
          </span>
          <span aria-hidden className={ink.quiet}>
            ·
          </span>
          <span className={failed ? ink.noteDanger : ink.meta}>{statusLabel}</span>
          {detail ? <Chevron open={open} /> : null}
        </Button>
        <Divider className="flex-1" />
      </div>
      {open && detail ? (
        <div className={cn(look.alertCard, ink.meta, 'w-full max-w-2xl px-3 py-2 whitespace-pre-wrap')}>{detail}</div>
      ) : null}
    </div>
  )
}

export const ItemView = memo(function ItemView({
  item,
  source,
  focused = false,
  hideThinking = false,
  opened = false,
  onToggle,
}: {
  item: ConversationItem
  source?: ConversationSource
  focused?: boolean
  hideThinking?: boolean
} & Opened) {
  if (item.kind === 'switch' && item.switch) return <SwitchDivider item={item} opened={opened} onToggle={onToggle} />
  if (item.kind === 'prompt') {
    const text = visiblePrompt(item.text) ?? (source && itemMedia(item).length ? null : '(no text)')
    return (
      <div className="flex flex-col items-end gap-1.5">
        <Images source={source} items={[item]} compact align="end" />
        {text ? (
          <div className={bubble({ state: 'prompt', focused })}>
            <Clamp key={String(focused)} open={focused || opened} onToggle={onToggle}>
              {text}
            </Clamp>
          </div>
        ) : null}
      </div>
    )
  }
  if (item.kind === 'reply')
    return <ReplyView item={item} source={source} focused={focused} hideThinking={hideThinking} opened={opened} onToggle={onToggle} />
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
  return <div className="flex flex-col items-end gap-1 wrap-anywhere pointer-coarse:gap-2" {...props} />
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
        <Clamp>{visiblePrompt(item.text) ?? '(no text)'}</Clamp>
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

function OutgoingThumb({ blob, index }: { blob: Blob; index: number }) {
  const url = useObjectUrl(blob)
  if (!url) return null
  return (
    <span className={`${look.pendingPanel} overflow-hidden`}>
      <img src={url} alt={`Picture ${index + 1}`} className="block size-16 object-cover" />
    </span>
  )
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
  const hasMedia = Boolean(message.images?.length || message.files?.length)
  const hasText = Boolean(visiblePrompt(message.text))
  return (
    <SentColumn data-outgoing={message.state}>
      {message.images?.length ? (
        <div className="flex max-w-full flex-wrap justify-end gap-1.5">
          {message.images.map((img, i) => (
            <OutgoingThumb key={img.id} blob={img.blob} index={i} />
          ))}
        </div>
      ) : null}
      {message.files?.length ? (
        <div className="flex max-w-full flex-wrap justify-end gap-1.5">
          {message.files.map((name, i) => (
            <span key={`${name}-${i}`} className={`${look.pendingPanel} ${ink.meta} max-w-48 truncate px-2 py-1`}>
              {name}
            </span>
          ))}
        </div>
      ) : null}
      {hasText || !hasMedia ? (
        <div className={bubble({ state: message.state === 'undelivered' || failed ? 'undelivered' : 'pending' })}>
          <Clamp>{message.text}</Clamp>
        </div>
      ) : null}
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
