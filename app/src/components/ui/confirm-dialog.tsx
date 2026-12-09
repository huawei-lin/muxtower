import { useRef, type KeyboardEvent, type ReactNode } from 'react'
import { MAC } from '@/lib/send-keys'
import { keysOf, matches } from '@/lib/shortcuts'
import { useKeyHints } from '@/lib/use-key-hints'
import { Banner } from './banner'
import { Button } from './button'
import { Dialog, DialogContent } from './dialog'
import { look } from './intents'

/**
 * How much a confirmation weighs, which decides its keys. Every confirm says it (`ConfirmDialog weight`):
 * - `normal`: what can be undone or got back (Archive: its history is kept, it can be resumed). It opens on
 *   its action, and Enter confirms.
 * - `destructive`: what cannot be undone, what discards data (Delete). It opens on Cancel, Enter does not
 *   confirm (on Cancel, Enter cancels), and ⌘↵ (Ctrl+Enter off a Mac) does.
 * Esc cancels both.
 */
export type ConfirmWeight = 'normal' | 'destructive'

const KEY = { normal: 'confirm', destructive: 'confirmDestructive' } as const

/** What takes Enter itself: Enter on it is its own (a button presses, a link follows). */
const OWN_ENTER =
  'button, a[href], select, summary, [role="button"], [role="option"], [role="menuitem"], [role="checkbox"], [role="radio"], [role="switch"], [role="tab"], [role="combobox"]'
/** A field text is typed into. */
const TEXT_FIELD =
  'input:not([type="checkbox"], [type="radio"], [type="button"], [type="submit"], [type="reset"], [type="hidden"], [type="range"], [type="color"], [type="file"]), textarea, [contenteditable="true"], [contenteditable=""]'

/** What Enter (no modifier) does in a confirmation, from where it is pressed: `confirm`, `nothing` (Enter is
 *  taken and dropped) or `own` (it keeps its own meaning: a button, a link, a field's new line). */
function plainEnter(target: EventTarget | null, dialog: HTMLElement, action: HTMLElement | null): 'confirm' | 'nothing' | 'own' {
  if (!(target instanceof Element)) return 'confirm'
  if (target === action) return 'confirm'
  const field = target.closest(TEXT_FIELD)
  if (field) {
    // a single-field form: Enter in its one line submits it, as a form's would; never with its list open
    const single = field instanceof HTMLInputElement && dialog.querySelectorAll(TEXT_FIELD).length === 1
    return single && field.getAttribute('aria-expanded') !== 'true' ? 'confirm' : 'own'
  }
  if (target.closest(OWN_ENTER)) return 'own'
  return 'confirm'
}

/**
 * Asks before an action, Cancel beside it: the app's one confirmation (`ConfirmWeight` for its keys). The
 * action shows its key (↵ or ⌘↵) where there is a keyboard to press it with (`useKeyHints`). Enter while
 * composing (an IME's candidate picked) never confirms. `children` stand between the description and the
 * buttons; an `error` (the action failed) shows above them, and the dialog stays.
 */
export function ConfirmDialog({
  weight,
  title,
  description,
  action,
  onConfirm,
  onCancel,
  pending = false,
  error,
  children,
}: {
  weight: ConfirmWeight
  title: string
  description?: ReactNode
  /** The action's button: its icon and words ("Archive"). */
  action: ReactNode
  onConfirm: () => void
  /** Cancel, Esc, the close button, a tap outside. */
  onCancel: () => void
  /** The action is under way: it cannot be asked for again. */
  pending?: boolean
  error?: Error | null
  children?: ReactNode
}) {
  const actionRef = useRef<HTMLButtonElement>(null)
  const cancelRef = useRef<HTMLButtonElement>(null)
  const hints = useKeyHints()
  const key = KEY[weight]
  const confirm = () => {
    if (!pending) onConfirm()
  }
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'Enter' || e.defaultPrevented || e.nativeEvent.isComposing || e.keyCode === 229) return
    if (matches('confirmDestructive', e)) {
      e.preventDefault() // ⌘↵ confirms either weight, from anywhere in it
      confirm()
      return
    }
    if (!matches('confirm', e)) return
    const does = plainEnter(e.target, e.currentTarget, actionRef.current)
    if (does === 'own') return
    e.preventDefault() // on the action itself too: a destructive one is not pressed by Enter
    if (weight === 'normal') confirm()
  }
  return (
    <Dialog open onOpenChange={(open) => open || onCancel()}>
      <DialogContent
        role="alertdialog"
        title={title}
        description={description}
        onKeyDown={onKeyDown}
        onOpenAutoFocus={(e) => {
          e.preventDefault()
          ;(weight === 'normal' ? actionRef : cancelRef).current?.focus()
        }}
      >
        {children}
        {error ? <Banner tone="error">{error.message}</Banner> : null}
        <div className="flex justify-end gap-2">
          <Button ref={cancelRef} variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            ref={actionRef}
            variant={weight === 'normal' ? 'primary' : 'danger'}
            disabled={pending}
            aria-keyshortcuts={weight === 'normal' ? 'Enter' : MAC ? 'Meta+Enter' : 'Control+Enter'}
            onClick={confirm}
          >
            {action}
            {hints ? (
              <kbd data-hint aria-hidden className={look.buttonKeys}>
                {keysOf(key)}
              </kbd>
            ) : null}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
