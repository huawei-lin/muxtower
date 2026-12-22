import { Send, Square, SquareCheck } from 'lucide-react'
import type { ClipboardEvent, KeyboardEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ink } from '@/components/ui/intents'
import { OptionNumber } from '@/components/ui/prompt-sheet'
import { cn } from '@/lib/cn'

/** The most the daemon types for one answer (`TYPED_CHARS`), counted as it counts: by character, an emoji one. */
const MOST = 500
const LINE = /[\r\n\t\u2028\u2029]+/g

/** A draft as it is sent: trimmed; null for none, or one too long. */
export const ownAnswer = (draft: string): string | null => {
  const text = draft.trim()
  return text && [...text].length <= MOST ? text : null
}

/**
 * A question's last option: an answer of the owner's own, where the daemon can give one (`free_text`). Picked, it
 * opens a field under it, one line: a line break pasted in becomes a space, as the agent's own row takes one line.
 * `sends`: it is the whole answer (a single choice), so the field has its own Send. An Enter that ends an input
 * method's composition only picks its word.
 */
export function OwnAnswer({
  n,
  role,
  open,
  onOpen,
  value,
  onChange,
  onEnter,
  sends,
  busy,
  size,
}: {
  n: number
  role?: 'checkbox' | 'radio'
  open: boolean
  onOpen: () => void
  value: string
  onChange: (text: string) => void
  onEnter?: () => void
  sends: boolean
  busy: boolean
  size: 'sm' | 'md'
}) {
  const ready = ownAnswer(value) !== null
  const Box = open ? SquareCheck : Square
  const over = [...value.trim()].length - MOST

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== 'Enter' || e.nativeEvent.isComposing || e.keyCode === 229) return
    e.preventDefault()
    if (ready && !busy) onEnter?.()
  }
  const onPaste = (e: ClipboardEvent<HTMLInputElement>) => {
    const pasted = e.clipboardData.getData('text')
    if (pasted.search(LINE) < 0) return
    e.preventDefault()
    const field = e.currentTarget
    const words = pasted.replace(LINE, ' ')
    onChange(value.slice(0, field.selectionStart ?? value.length) + words + value.slice(field.selectionEnd ?? value.length))
  }

  return (
    <div className="flex min-w-0 flex-col gap-2">
      <Button
        variant="option"
        size={null}
        role={role}
        aria-checked={role ? open : undefined}
        aria-expanded={role ? undefined : open}
        aria-keyshortcuts={n < 10 ? String(n) : undefined}
        disabled={busy}
        onClick={onOpen}
        className={cn('items-start', size === 'md' ? 'min-h-10' : 'min-h-8')}
      >
        <OptionNumber n={n} on={open} />
        <span className="min-w-0 flex-1">Type your own answer</span>
        {role === 'checkbox' ? <Box className={cn('mt-0.5 size-4 shrink-0', open ? ink.accent : ink.quiet)} aria-hidden /> : null}
      </Button>
      {open ? (
        <div className="flex items-center gap-2">
          <Input
            autoFocus
            aria-label="Your own answer"
            placeholder="Your answer"
            autoComplete="off"
            enterKeyHint={sends ? 'send' : 'done'}
            value={value}
            readOnly={busy}
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={onKeyDown}
            onPaste={onPaste}
          />
          {sends ? (
            <Button variant="approve" size="md" disabled={busy || !ready} onClick={onEnter}>
              <Send /> Send
            </Button>
          ) : null}
        </div>
      ) : null}
      {open && over > 0 ? <p className={ink.noteWarning}>{over} characters too long</p> : null}
    </div>
  )
}
