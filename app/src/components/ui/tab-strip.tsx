import { Slot, Slottable } from '@radix-ui/react-slot'
import { Pin, X } from 'lucide-react'
import type { ComponentProps, CSSProperties, DragEvent, KeyboardEvent, MouseEvent, ReactElement, ReactNode, Ref } from 'react'
import { cn } from '@/lib/cn'
import { ScrollRow } from './scroll-row'

/**
 * A horizontal strip of tabs at the top of a pane: tabs shrink proportionally to fit the available width
 * down to a readable minimum (`min-w-16`), and fall back to sideways scrolling (`ScrollRow`) only once the
 * bar is full beyond that floor.
 */
export function TabStrip({
  label,
  component,
  scrollRef,
  className,
  children,
}: {
  label: string
  /** Fixed name for diagnostics (`data-component`). */
  component?: string
  scrollRef?: Ref<HTMLDivElement>
  className?: string
  children: ReactNode
}) {
  return (
    <nav
      aria-label={label}
      data-component={component}
      data-own-swipe
      className={cn('shrink-0 border-b border-border bg-surface', className)}
    >
      <ScrollRow ref={scrollRef} className="items-stretch">
        {children}
      </ScrollRow>
    </nav>
  )
}

export interface TabStripItemProps {
  /** Outer wrapper ref (e.g. dnd-kit `setNodeRef`). */
  ref?: Ref<HTMLDivElement>
  /** Router `<Link>` element for the tab's primary target; omitted in drag overlays. */
  link?: ReactElement
  icon?: ReactNode
  label: string
  title?: string
  active?: boolean
  /** Highlighted when the tab has unread activity or needs attention. */
  emphasis?: boolean
  /** Quieter when the session is offline or no longer listed. */
  dim?: boolean
  /** Left faint in its slot while being dragged. */
  dragging?: boolean
  /** Drawn inside a `DragOverlay`: lifted with a shadow and grabbing cursor. */
  lifted?: boolean
  /** Pinned tabs stay open and are not replaced by normal session clicks. */
  pinned?: boolean
  onTogglePin?: () => void
  pinLabel?: string
  /** Middle-click or × closes the tab. */
  onClose?: () => void
  closeLabel?: string
  /** Drag attributes and listeners spread onto the tab's primary trigger (not the close button). */
  dragProps?: Record<string, unknown>
  /** Swallows the click fired right after finishing a drag. */
  onClickCapture?: (e: MouseEvent) => void
  onKeyDown?: (e: KeyboardEvent) => void
  style?: CSSProperties
  'data-tab-id'?: string
}

/**
 * One tab in a `TabStrip`: shows a status icon, truncated name, and close button (`×` or middle-click).
 * The active tab sits on the pane's ground with an accent underline; inactive tabs brighten on hover.
 */
export function TabStripItem({
  ref,
  link,
  icon,
  label,
  title,
  active = false,
  emphasis = false,
  dim = false,
  dragging = false,
  lifted = false,
  pinned = false,
  onTogglePin,
  pinLabel,
  onClose,
  closeLabel,
  dragProps,
  onClickCapture,
  onKeyDown,
  style,
  'data-tab-id': tabId,
}: TabStripItemProps) {
  const showPinAtRest = Boolean(onTogglePin && !lifted && pinned)
  const showCloseAtRest = Boolean(onClose && !lifted && active)
  const triggerClass = cn(
    'flex h-full min-w-0 flex-1 items-center text-left text-xs select-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus',
    lifted
      ? cn('gap-1.5 pl-3', pinned ? 'pr-1' : 'pr-3')
      : cn(
          'gap-1 pl-2 @[104px]/tab:gap-1.5 @[104px]/tab:pl-2.5',
          showPinAtRest && showCloseAtRest ? 'pr-11' : showPinAtRest || showCloseAtRest ? 'pr-6' : 'pr-2',
        ),
    emphasis ? 'font-semibold text-fg' : active ? 'font-medium text-fg' : 'font-normal',
  )

  const {
    onMouseDown: dragMouseDown,
    onTouchStart: dragTouchStart,
    onKeyDown: dragKeyDown,
    tabIndex: _dragTabIndex,
    ...dragAttrs
  } = (dragProps ?? {}) as {
    onMouseDown?: (e: MouseEvent) => void
    onTouchStart?: (e: unknown) => void
    onKeyDown?: (e: KeyboardEvent) => void
    tabIndex?: number
    [key: string]: unknown
  }

  const handleMouseDown = (e: MouseEvent<HTMLDivElement>) => {
    // Prevent browser middle-click autoscroll so auxclick cleanly closes the tab.
    if (e.button === 1 && onClose) {
      e.preventDefault()
      return
    }
    dragMouseDown?.(e)
  }

  const handleAuxClick = (e: MouseEvent<HTMLDivElement>) => {
    if (e.button !== 1 || !onClose) return
    e.preventDefault()
    e.stopPropagation()
    onClose()
  }

  const triggerProps: ComponentProps<'button'> & Record<string, unknown> = {
    ...dragAttrs,
    draggable: false,
    title: title ?? label,
    'aria-current': active ? 'page' : undefined,
    onDragStart: (e: DragEvent) => e.preventDefault(),
    onKeyDown: (e: KeyboardEvent) => {
      onKeyDown?.(e)
      if (!e.defaultPrevented) dragKeyDown?.(e)
    },
    className: triggerClass,
  }

  const content = (
    <>
      {icon ? <span className="inline-flex shrink-0 items-center">{icon}</span> : null}
      <span className="min-w-0 flex-1 truncate">{label}</span>
    </>
  )

  return (
    <div
      ref={ref}
      style={style}
      data-tab-id={tabId}
      data-tab-active={active ? 'true' : undefined}
      onMouseDown={handleMouseDown}
      onTouchStart={dragTouchStart as ComponentProps<'div'>['onTouchStart']}
      onAuxClick={handleAuxClick}
      onClickCapture={onClickCapture}
      className={cn(
        'group/tab @container/tab relative flex h-9 items-center [-webkit-touch-callout:none] transition-colors',
        lifted
          ? 'min-w-16 max-w-52 shrink-0 cursor-grabbing rounded-md border border-border bg-bg text-fg shadow-card'
          : cn(
              'min-w-16 max-w-52 flex-1 basis-0 border-r border-border',
              active
                ? "bg-bg text-fg after:pointer-events-none after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 after:bg-accent after:content-['']"
                : 'bg-surface text-fg-muted hover:bg-surface-muted/60 hover:text-fg',
            ),
        dim && 'opacity-60',
        dragging && 'opacity-30',
      )}
    >
      {link ? (
        <Slot {...triggerProps}>
          <Slottable>{link}</Slottable>
          {content}
        </Slot>
      ) : (
        <div className={triggerClass} title={title ?? label}>
          {content}
        </div>
      )}
      {!lifted && (onTogglePin || onClose) ? (
        <div
          className={cn(
            'pointer-events-none absolute top-0 right-0 bottom-0 flex items-center pr-1',
            showPinAtRest || showCloseAtRest
              ? cn('bg-gradient-to-l from-75% to-transparent pl-2', active ? 'from-bg' : 'from-surface group-hover/tab:from-surface-muted')
              : 'group-focus-within/tab:bg-gradient-to-l group-focus-within/tab:from-surface-muted group-focus-within/tab:from-75% group-focus-within/tab:to-transparent group-focus-within/tab:pl-2 group-hover/tab:bg-gradient-to-l group-hover/tab:from-surface-muted group-hover/tab:from-75% group-hover/tab:to-transparent group-hover/tab:pl-2',
          )}
        >
          {onTogglePin ? (
            <button
              type="button"
              aria-pressed={pinned}
              aria-label={pinLabel ?? (pinned ? `Unpin ${label}` : `Pin ${label}`)}
              title={pinLabel ?? (pinned ? `Unpin ${label}` : `Pin ${label}`)}
              onMouseDown={(e) => e.stopPropagation()}
              onPointerDown={(e) => e.stopPropagation()}
              onTouchStart={(e) => e.stopPropagation()}
              onClick={(e) => {
                e.preventDefault()
                e.stopPropagation()
                onTogglePin()
              }}
              className={cn(
                'flex h-5 shrink-0 items-center justify-center rounded-sm transition-opacity hover:bg-surface-muted focus-visible:pointer-events-auto focus-visible:w-5 focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-focus',
                pinned
                  ? 'pointer-events-auto w-5 text-accent opacity-100'
                  : 'pointer-events-none hidden w-0 overflow-hidden text-fg-muted opacity-0 @[104px]/tab:flex @[104px]/tab:group-focus-within/tab:pointer-events-auto @[104px]/tab:group-focus-within/tab:w-5 @[104px]/tab:group-focus-within/tab:opacity-70 @[104px]/tab:group-hover/tab:pointer-events-auto @[104px]/tab:group-hover/tab:w-5 @[104px]/tab:group-hover/tab:opacity-70 hover:text-fg hover:opacity-100 pointer-coarse:@[104px]/tab:pointer-events-auto pointer-coarse:@[104px]/tab:w-5 pointer-coarse:@[104px]/tab:opacity-70',
              )}
            >
              <Pin aria-hidden className="size-3" />
            </button>
          ) : null}
          {onClose ? (
            <button
              type="button"
              aria-label={closeLabel ?? `Close ${label}`}
              title={closeLabel ?? `Close ${label}`}
              onMouseDown={(e) => e.stopPropagation()}
              onPointerDown={(e) => e.stopPropagation()}
              onTouchStart={(e) => e.stopPropagation()}
              onClick={(e) => {
                e.preventDefault()
                e.stopPropagation()
                onClose()
              }}
              className={cn(
                'flex h-5 shrink-0 items-center justify-center rounded-sm text-fg-muted transition-opacity hover:bg-surface-muted hover:text-fg focus-visible:pointer-events-auto focus-visible:w-5 focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-focus',
                active
                  ? 'pointer-events-auto w-5 opacity-70 hover:opacity-100'
                  : 'pointer-events-none w-0 overflow-hidden opacity-0 group-focus-within/tab:pointer-events-auto group-focus-within/tab:w-5 group-focus-within/tab:opacity-70 group-hover/tab:pointer-events-auto group-hover/tab:w-5 group-hover/tab:opacity-70 hover:opacity-100 pointer-coarse:pointer-events-auto pointer-coarse:w-5 pointer-coarse:opacity-70',
              )}
            >
              <X aria-hidden className="size-3.5" />
            </button>
          ) : null}
        </div>
      ) : lifted && pinned ? (
        <span className="mr-2 inline-flex shrink-0 items-center text-accent">
          <Pin aria-hidden className="size-3" />
        </span>
      ) : null}
    </div>
  )
}
