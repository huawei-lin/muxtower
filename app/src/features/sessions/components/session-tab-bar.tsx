import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  MouseSensor,
  TouchSensor,
  defaultDropAnimation,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragStartEvent,
} from '@dnd-kit/core'
import { restrictToHorizontalAxis } from '@dnd-kit/modifiers'
import { SortableContext, horizontalListSortingStrategy, sortableKeyboardCoordinates, useSortable } from '@dnd-kit/sortable'
import { CSS as DndCSS } from '@dnd-kit/utilities'
import { Link, useNavigate } from '@tanstack/react-router'
import { useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'
import { useReducedMotion } from '@/components/ui/sortable'
import { StatusIcon } from '@/components/ui/status-icon'
import { TabStrip, TabStripItem } from '@/components/ui/tab-strip'
import { needsYou } from '@/lib/needs-you'
import { displayState, isAssistant, type SessionEntry } from '../model/facets'
import type { SessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'

const DRAG_PX = 6
const LIFT_MS = 250
const LIFT_TOLERANCE_PX = 8

/**
 * Multi-tab bar for the right-side session pane on desktop/tablet. Shows live session status, unread/needs-you
 * emphasis, middle-click / × closing, and drag-to-reorder (plus Alt+←/→ from the keyboard).
 */
export function SessionTabBar({ entries, activeKey, loading = false }: { entries: SessionEntry[]; activeKey?: string; loading?: boolean }) {
  const navigate = useNavigate()
  const tabs = useSessionTabs((s) => s.tabs)
  const closeTab = useSessionTabs((s) => s.closeTab)
  const togglePinTab = useSessionTabs((s) => s.togglePinTab)
  const reorderTabs = useSessionTabs((s) => s.reorderTabs)
  const rowRef = useRef<HTMLDivElement>(null)
  const still = useReducedMotion()
  const [lifted, setLifted] = useState<{ id: string; width?: number } | null>(null)
  const droppedAt = useRef(Number.NEGATIVE_INFINITY)

  const entryByKey = useMemo(() => new Map(entries.map((e) => [e.key, e])), [entries])
  const ids = useMemo(() => tabs.map((t) => t.key), [tabs])

  const sensors = useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance: DRAG_PX } }),
    useSensor(TouchSensor, { activationConstraint: { delay: LIFT_MS, tolerance: LIFT_TOLERANCE_PX } }),
    useSensor(KeyboardSensor, {
      coordinateGetter: sortableKeyboardCoordinates,
      keyboardCodes: { start: ['Space'], cancel: ['Escape'], end: ['Space'] },
    }),
  )

  // Keep the active tab visible inside the horizontal scroll row when switching sessions.
  useLayoutEffect(() => {
    const el = rowRef.current
    const activeEl = el?.querySelector<HTMLElement>('[data-tab-active="true"]')
    if (!el || !activeEl) return
    const left = activeEl.getBoundingClientRect().left - el.getBoundingClientRect().left + el.scrollLeft
    const width = activeEl.getBoundingClientRect().width
    if (left < el.scrollLeft || left + width > el.scrollLeft + el.clientWidth) {
      el.scrollLeft = left - el.clientWidth / 2 + width / 2
    }
  }, [activeKey, tabs.length])

  if (tabs.length < 2 && !tabs.some((t) => t.pinned)) return null

  const handleClose = (tab: SessionTab) => {
    const { closedActive, next } = closeTab(tab.key, activeKey)
    if (!closedActive) return
    if (next) {
      void navigate({
        to: '/d/$daemonId/s/$sessionId',
        params: { daemonId: next.daemonId, sessionId: next.sessionId },
        search: true,
      })
    } else {
      void navigate({ to: '/', search: true })
    }
  }

  const viewOf = (tab: SessionTab) => {
    const entry = entryByKey.get(tab.key)
    const label = entry?.session.name ?? tab.name ?? tab.sessionId
    const icon = entry ? (
      <StatusIcon
        state={displayState(entry.session)}
        assistant={isAssistant(entry.session)}
        unread={entry.session.unread}
        className="size-3.5"
      />
    ) : null
    const emphasis = Boolean(entry && (entry.session.unread || needsYou(entry.session)))
    const dim = Boolean(entry?.session.offline || (!entry && !loading))
    return { label, icon, emphasis, dim }
  }

  const liftedTab = lifted ? tabs.find((t) => t.key === lifted.id) : undefined
  const liftedView = liftedTab ? viewOf(liftedTab) : undefined

  return (
    <TabStrip label="Open sessions" component="session tabs" scrollRef={rowRef}>
      <DndContext
        sensors={sensors}
        modifiers={[restrictToHorizontalAxis]}
        autoScroll={{ threshold: { x: 0.15, y: 0 }, acceleration: 8 }}
        onDragStart={(e: DragStartEvent) => {
          const width = e.active.rect.current.initial?.width
          setLifted({ id: String(e.active.id), width: width ? Math.round(width) : undefined })
        }}
        onDragCancel={() => setLifted(null)}
        onDragEnd={(e: DragEndEvent) => {
          setLifted(null)
          if (!(e.activatorEvent instanceof KeyboardEvent)) droppedAt.current = performance.now()
          if (e.over && e.active.id !== e.over.id) {
            reorderTabs(String(e.active.id), String(e.over.id))
          }
        }}
      >
        <SortableContext items={ids} strategy={horizontalListSortingStrategy}>
          {tabs.map((tab, index) => {
            const view = viewOf(tab)
            return (
              <SortableSessionTab
                key={tab.key}
                tab={tab}
                active={tab.key === activeKey}
                still={still}
                label={view.label}
                icon={view.icon}
                emphasis={view.emphasis}
                dim={view.dim}
                onTogglePin={() => togglePinTab(tab.key)}
                onClose={() => handleClose(tab)}
                onStep={(by) => {
                  const target = tabs[index + by]
                  if (target) reorderTabs(tab.key, target.key)
                }}
                onClickCapture={(e) => {
                  if (performance.now() - droppedAt.current < 80) {
                    e.preventDefault()
                    droppedAt.current = Number.NEGATIVE_INFINITY
                  }
                }}
              />
            )
          })}
        </SortableContext>
        <DragOverlay dropAnimation={still ? null : defaultDropAnimation}>
          {liftedTab && liftedView ? (
            <TabStripItem
              lifted
              active={liftedTab.key === activeKey}
              pinned={Boolean(liftedTab.pinned)}
              label={liftedView.label}
              icon={liftedView.icon}
              emphasis={liftedView.emphasis}
              dim={liftedView.dim}
              style={lifted?.width ? { width: lifted.width } : undefined}
            />
          ) : null}
        </DragOverlay>
      </DndContext>
    </TabStrip>
  )
}

function SortableSessionTab({
  tab,
  active,
  still,
  label,
  icon,
  emphasis,
  dim,
  onTogglePin,
  onClose,
  onStep,
  onClickCapture,
}: {
  tab: SessionTab
  active: boolean
  still: boolean
  label: string
  icon: ReturnType<typeof StatusIcon> | null
  emphasis: boolean
  dim: boolean
  onTogglePin: () => void
  onClose: () => void
  onStep: (by: -1 | 1) => void
  onClickCapture: (e: MouseEvent) => void
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: tab.key,
    transition: still ? null : undefined,
  })
  const { role: _, ...described } = attributes
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
      e.preventDefault()
      onStep(e.key === 'ArrowLeft' ? -1 : 1)
    }
  }
  return (
    <TabStripItem
      ref={setNodeRef}
      data-tab-id={tab.key}
      active={active}
      emphasis={emphasis}
      dim={dim}
      dragging={isDragging}
      label={label}
      icon={icon}
      pinned={Boolean(tab.pinned)}
      onTogglePin={onTogglePin}
      pinLabel={tab.pinned ? `Unpin tab ${label}` : `Pin tab ${label}`}
      onClose={onClose}
      closeLabel={`Close ${label}`}
      onClickCapture={onClickCapture}
      onKeyDown={onKeyDown}
      dragProps={{ ...described, ...listeners }}
      style={{ transform: DndCSS.Translate.toString(transform), transition: still ? undefined : transition }}
      link={<Link to="/d/$daemonId/s/$sessionId" params={{ daemonId: tab.daemonId, sessionId: tab.sessionId }} search={true} />}
    />
  )
}
