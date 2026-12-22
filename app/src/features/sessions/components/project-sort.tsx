import {
  DndContext,
  DragOverlay,
  defaultDropAnimation,
  type Announcements,
  type DragEndEvent,
  type DragStartEvent,
  type UniqueIdentifier,
} from '@dnd-kit/core'
import { restrictToVerticalAxis } from '@dnd-kit/modifiers'
import { SortableContext, useSortable, verticalListSortingStrategy } from '@dnd-kit/sortable'
import { CSS as DndCSS } from '@dnd-kit/utilities'
import { useLayoutEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode, type TouchEvent } from 'react'
import { ArrowDown, ArrowUp, MoreHorizontal, Send } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { ProjectHuePicker } from '@/components/ui/project-hue'
import { sortLook, useDropClick, useReducedMotion, useSortSensors } from '@/components/ui/sortable'
import { cn } from '@/lib/cn'
import { useSaveTeamTrust, useTeamTrust } from '@/lib/team-trust'
import { useProjectHue, useSaveProjectColour } from '../api/use-project-colours'
import { movedTo } from '../model/project-order'
import { HandoffRoleDialog } from './handoff-role-dialog'

/** The owner's order of projects (kept on the hub) and how a new one is kept. */
export interface ProjectOrdering {
  stored: readonly string[]
  save: (projects: string[]) => void
}

/** What a project's header gets to be put in order: its ⋮⋮ handle (a mouse, the keyboard), what its fold
 *  button takes (a held finger; the click a drop ends with is no fold), and Move up / Move down (none at an end). */
export interface HeaderSort {
  handle: Record<string, unknown> & { ref: (el: HTMLElement | null) => void; label: string }
  hold: {
    onTouchStart?: (e: TouchEvent) => void
    onContextMenu: (e: MouseEvent) => void
    onClickCapture: (e: MouseEvent) => void
    className: string
  }
  up?: () => void
  down?: () => void
}

/**
 * The project groups of the list, put in order by hand (dnd-kit's sortable, one axis): a group's header is
 * picked up by its ⋮⋮ handle (a mouse; Space, the arrows and Space from the keyboard, announced) or held on a
 * touch screen, and the groups it passes slide aside (not with reduced motion); the list scrolls near its
 * edges. Nothing else listens: a wheel or a swipe over a header scrolls the list as ever. `ids` are the
 * project groups' keys as shown; a drop keeps the order on the hub, moving that project only (`movedTo`), whatever the view hides.
 */
export function ProjectSort({
  ids,
  labelOf,
  ordering,
  overlay,
  children,
}: {
  ids: string[]
  labelOf: (id: string) => string
  ordering: ProjectOrdering
  overlay: (id: string) => ReactNode
  children: ReactNode
}) {
  const sensors = useSortSensors()
  const still = useReducedMotion()
  const [lifted, setLifted] = useState<string | null>(null)
  const wandered = useRef(false)
  const at = (id: UniqueIdentifier) => ids.indexOf(String(id)) + 1
  const name = (id: UniqueIdentifier) => labelOf(String(id))
  const announcements: Announcements = {
    onDragStart: ({ active }) => `Picked up ${name(active.id)}, project ${at(active.id)} of ${ids.length}.`,
    onDragOver: ({ active, over }) => {
      // Over itself as it is picked up: the pick-up is what is said.
      if (over && over.id !== active.id) wandered.current = true
      return over && wandered.current ? `${name(active.id)} moved to place ${at(over.id)} of ${ids.length}.` : undefined
    },
    onDragEnd: ({ active, over }) =>
      over ? `${name(active.id)} put at place ${at(over.id)} of ${ids.length}.` : `${name(active.id)} put back.`,
    onDragCancel: ({ active }) => `${name(active.id)} put back where it was.`,
  }
  return (
    <DndContext
      sensors={sensors}
      modifiers={[restrictToVerticalAxis]}
      autoScroll={{ threshold: { x: 0, y: 0.15 }, acceleration: 10 }}
      accessibility={{
        announcements,
        screenReaderInstructions: {
          draggable: 'To move a project, press Space, then the up and down arrows, then Space to put it down, or Escape to put it back.',
        },
      }}
      onDragStart={(e: DragStartEvent) => {
        setLifted(String(e.active.id))
        wandered.current = false
        if (typeof window.TouchEvent !== 'undefined' && e.activatorEvent instanceof window.TouchEvent) navigator.vibrate?.(10)
      }}
      onDragCancel={() => setLifted(null)}
      onDragEnd={(e: DragEndEvent) => {
        setLifted(null)
        if (!e.over || e.active.id === e.over.id) return
        ordering.save(movedTo(ordering.stored, ids.map(labelOf), labelOf(String(e.active.id)), ids.indexOf(String(e.over.id))))
      }}
    >
      <SortableContext items={ids} strategy={verticalListSortingStrategy}>
        {children}
      </SortableContext>
      <DragOverlay dropAnimation={still ? null : defaultDropAnimation}>
        {lifted ? <div className={sortLook.lifted}>{overlay(lifted)}</div> : null}
      </DragOverlay>
    </DndContext>
  )
}

/** A project's group in the sortable list: it slides as another passes, stays faint where it was while it is
 *  in hand, and hands its header what it is moved by (`HeaderSort`: the same object until it changes, so that the
 *  header is not drawn again for a session opened). */
export function SortableGroup({
  id,
  label,
  ids,
  ordering,
  labelOf,
  children,
}: {
  id: string
  label: string
  ids: string[]
  ordering: ProjectOrdering
  labelOf: (id: string) => string
  children: (sort: HeaderSort) => ReactNode
}) {
  const still = useReducedMotion()
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({
    id,
    transition: still ? null : undefined,
  })
  const swallowDropClick = useDropClick(id)
  const at = ids.indexOf(id)
  const first = at <= 0
  const last = at < 0 || at === ids.length - 1
  // What a move goes by when it is made: read then, so that `sort` stays the same while the header's own say does.
  const now = useRef({ ids, ordering, labelOf })
  useLayoutEffect(() => {
    now.current = { ids, ordering, labelOf }
  })
  const sort = useMemo((): HeaderSort => {
    // Up or down: past the next project shown, whatever the view hides between them.
    const step = (by: -1 | 1) => () => {
      const { ids, ordering, labelOf } = now.current
      ordering.save(movedTo(ordering.stored, ids.map(labelOf), label, ids.indexOf(id) + by))
    }
    return {
      handle: { ...attributes, ...listeners, ref: setActivatorNodeRef, label: `Move ${label}` },
      hold: {
        onTouchStart: listeners?.onTouchStart as ((e: TouchEvent) => void) | undefined,
        onContextMenu: (e) => {
          // A held finger is a pick-up here, not the browser's menu.
          if (e.nativeEvent instanceof PointerEvent && e.nativeEvent.pointerType === 'touch') e.preventDefault()
        },
        onClickCapture: swallowDropClick,
        className: sortLook.hold,
      },
      up: first ? undefined : step(-1),
      down: last ? undefined : step(1),
    }
  }, [id, label, first, last, attributes, listeners, setActivatorNodeRef, swallowDropClick])
  return (
    <section
      ref={setNodeRef}
      aria-label={label}
      className={cn('group/sort', isDragging && sortLook.from)}
      style={{ transform: DndCSS.Translate.toString(transform), transition: still ? undefined : transition }}
    >
      {children(sort)}
    </section>
  )
}

/** A project header's "⋯": Move up and Move down, the way to put it in order without dragging (off where it
 *  has nowhere to go), its default hand-off role (whom its Todo items go to), its team trust (muxtower trusts
 *  the project's own repository for the owner; read when the menu opens) and its colour (`ProjectHuePicker`),
 *  kept on the hub and shown everywhere at once. */
export function ProjectMenu({ label, sort }: { label: string; sort?: HeaderSort }) {
  const hue = useProjectHue(label)
  const save = useSaveProjectColour()
  const [handoff, setHandoff] = useState(false)
  const [open, setOpen] = useState(false)
  const trust = useTeamTrust(label, open)
  const saveTrust = useSaveTeamTrust()
  return (
    <>
      {handoff ? <HandoffRoleDialog project={label} onClose={() => setHandoff(false)} /> : null}
      <DropdownMenu open={open} onOpenChange={setOpen}>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon-xs" className="shrink-0" aria-label={`More for ${label}`} title={`More for ${label}`}>
            <MoreHorizontal />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuLabel>{label}</DropdownMenuLabel>
          <DropdownMenuItem icon={ArrowUp} disabled={!sort?.up} onSelect={sort?.up}>
            Move up
          </DropdownMenuItem>
          <DropdownMenuItem icon={ArrowDown} disabled={!sort?.down} onSelect={sort?.down}>
            Move down
          </DropdownMenuItem>
          <DropdownMenuItem icon={Send} onSelect={() => setHandoff(true)}>
            Default hand-off role…
          </DropdownMenuItem>
          <DropdownMenuCheckboxItem
            checked={trust.data?.enabled ?? false}
            disabled={!trust.data || saveTrust.isPending}
            onCheckedChange={(enabled) => saveTrust.mutate({ project: label, enabled })}
            title="Answer a session's folder trust prompt for you when the folder is in this project's own repository and runs nothing its other folders do not"
          >
            Trust the team’s repository
          </DropdownMenuCheckboxItem>
          <DropdownMenuSeparator />
          <ProjectHuePicker hue={hue} onPick={(picked) => save.mutate({ project: label, hue: picked })} />
        </DropdownMenuContent>
      </DropdownMenu>
    </>
  )
}
