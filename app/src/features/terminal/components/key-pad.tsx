import { CornerDownLeft } from 'lucide-react'
import type { ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/cn'
import { useRepeatPress } from '@/components/ui/press'

interface KeyDef {
  key: string
  label: ReactNode
  name: string
  repeat?: boolean
  /** Its place in a narrow composer's two rows: 2 editing columns, a gap column, 3 arrow columns, Enter.
   *  A wide composer shows the keys in one row, in this order. */
  at: string
}

/** Where a keyboard has them: the editing keys on the left (esc interrupts or closes a dialog, ^C, ^U clears
 *  the agent's input line, ⇧tab cycles its mode), the arrows (an inverted T in two rows), and Enter at the
 *  right edge, over Send. */
const KEYS: KeyDef[] = [
  { key: 'Escape', label: 'esc', name: 'Escape', at: 'col-start-1 row-start-1' },
  { key: 'C-c', label: '^C', name: 'Control C', at: 'col-start-1 row-start-2' },
  { key: 'C-u', label: '^U', name: 'Control U', at: 'col-start-2 row-start-2' },
  { key: 'BTab', label: '⇧tab', name: 'Shift Tab', at: 'col-start-2 row-start-1' },
  { key: 'Left', label: '←', name: 'Left', repeat: true, at: 'col-start-4 row-start-2 @md:ml-1' },
  { key: 'Up', label: '↑', name: 'Up', repeat: true, at: 'col-start-5 row-start-1' },
  { key: 'Down', label: '↓', name: 'Down', repeat: true, at: 'col-start-5 row-start-2' },
  { key: 'Right', label: '→', name: 'Right', repeat: true, at: 'col-start-6 row-start-2' },
  { key: 'Enter', label: <CornerDownLeft />, name: 'Enter', at: 'col-start-7 row-span-2 row-start-1 h-auto @md:h-9' },
]

/** The names of the pad's keys. */
export const PAD_KEYS = KEYS.map((k) => k.key)

/** The keys an agent's TUI needs that a phone keyboard lacks. `keys`: the ones this session takes
 *  (empty: all). `guarded`: keys that ask before they go (`useGuardedKeys`): they never repeat while
 *  held, so the tap that confirms one is always a tap of its own. */
export function KeyPad({
  keys,
  onKey,
  guarded = [],
  held,
  className,
}: {
  keys: string[]
  onKey: (key: string) => void
  guarded?: string[]
  /** The key a computer's keyboard holds down for it (`InputBar`): shown pressed. */
  held?: string | null
  className?: string
}) {
  const fire = (key: string) => {
    navigator.vibrate?.(8)
    onKey(key)
  }
  const shown = KEYS.filter((k) => !keys.length || keys.includes(k.key))
  // Only an interrupt key (Remote Control): one labelled key, not a pad.
  const sparse = shown.length < 3

  return (
    // A composer 28rem wide or more (keys of about 44 px) has them in one row; a phone's, in two.
    <div className={cn('@container', className)}>
      <div
        role="toolbar"
        aria-label="Keys"
        className={
          sparse
            ? 'flex gap-1.5'
            : 'grid grid-cols-[repeat(2,minmax(0,1fr))_0.25rem_repeat(4,minmax(0,1fr))] grid-rows-2 gap-1.5 @md:flex @md:*:min-w-0 @md:*:flex-1'
        }
      >
        {shown.map((k) => (
          <PadKey
            key={k.key}
            name={k.name}
            className={cn(!sparse && k.at, sparse && 'px-3')}
            held={held === k.key}
            fire={() => fire(k.key)}
            repeat={Boolean(k.repeat) && !guarded.includes(k.key)}
          >
            {sparse && k.key === 'Escape' ? 'esc · interrupt' : k.label}
          </PadKey>
        ))}
      </div>
    </div>
  )
}

/** One key: sent on a tap (on release), repeated while held still, nothing when a scroll starts on it. */
function PadKey({
  name,
  held,
  className,
  fire,
  repeat,
  children,
}: {
  name: string
  held?: boolean
  className?: string
  fire: () => void
  repeat: boolean
  children: ReactNode
}) {
  const press = useRepeatPress(fire, repeat)
  return (
    <Button
      variant="secondary"
      size="key"
      aria-label={name}
      title={name}
      data-held={held || undefined}
      className={cn('touch-manipulation', className)}
      {...press}
    >
      {children}
    </Button>
  )
}
