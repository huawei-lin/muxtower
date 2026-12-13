import { useEffect, useRef, type KeyboardEvent, type ReactNode } from 'react'
import { ariaKeysOf, keysOf, matches, type ShortcutId } from '@/lib/shortcuts'
import { useKeyHints } from '@/lib/use-key-hints'
import { Banner } from './banner'
import { Button, type ButtonProps } from './button'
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

/** What each weight does: its key (`lib/shortcuts.ts`), its action's look, where focus goes on open, and
 *  whether plain Enter confirms. */
const WEIGHT = {
  normal: { key: 'confirm', variant: 'primary', focus: 'action', enterConfirms: true },
  destructive: { key: 'confirmDestructive', variant: 'danger', focus: 'cancel', enterConfirms: false },
} as const satisfies Record<
  ConfirmWeight,
  { key: ShortcutId; variant: ButtonProps['variant']; focus: 'action' | 'cancel'; enterConfirms: boolean }
>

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

/** An action under way (a TanStack mutation fits): it cannot be asked for again meanwhile, its failure shows,
 *  and Cancel forgets that failure (`reset`), so the dialog opened again starts clean. */
export interface ConfirmProgress {
  isPending: boolean
  error: Error | null
  reset?: () => void
}

/**
 * Asks before an action, Cancel beside it: the app's one confirmation (`ConfirmWeight` for its keys). The
 * action shows its key (↵ or ⌘↵) where there is a keyboard to press it with (`useKeyHints`). Enter while
 * composing (an IME's candidate picked) never confirms; nor does any other Enter than the weight's own
 * (Shift+Enter on the action is dropped, not pressed). `children` stand between the description and the
 * buttons; a failure (`progress.error`) shows above them, and the dialog stays, the focus back on the action.
 * The weight may change while it is open (a session starts working): the keys follow, the focus stays.
 * `disabled`: the action cannot be done now (its reason shown in `children`); no key confirms it either.
 */
export function ConfirmDialog({
  weight,
  title,
  description,
  action,
  onConfirm,
  onCancel,
  progress,
  disabled = false,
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
  progress?: ConfirmProgress
  disabled?: boolean
  children?: ReactNode
}) {
  const actionRef = useRef<HTMLButtonElement>(null)
  const cancelRef = useRef<HTMLButtonElement>(null)
  const hints = useKeyHints()
  const w = WEIGHT[weight]
  const pending = progress?.isPending ?? false
  const confirm = () => {
    if (!pending && !disabled) onConfirm()
  }
  const cancel = () => {
    progress?.reset?.()
    onCancel()
  }
  // A disabled button loses the focus: when the action is done (failed: the dialog stays), it gets it back.
  const wasPending = useRef(pending)
  useEffect(() => {
    const dialog = actionRef.current?.closest('[role="alertdialog"]')
    if (wasPending.current && !pending && dialog && !dialog.contains(document.activeElement)) actionRef.current?.focus()
    wasPending.current = pending
  }, [pending])
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'Enter' || e.defaultPrevented || e.nativeEvent.isComposing || e.keyCode === 229) return
    if (matches('confirmDestructive', e)) {
      e.preventDefault() // ⌘↵ confirms either weight, from anywhere in it
      confirm()
      return
    }
    if (plainEnter(e.target, e.currentTarget, actionRef.current) === 'own') return
    // Any other Enter (Shift, Alt, on the action itself too) is taken: only the weight's own chord confirms.
    e.preventDefault()
    if (w.enterConfirms && matches('confirm', e)) confirm()
  }
  return (
    <Dialog open onOpenChange={(open) => open || cancel()}>
      <DialogContent
        role="alertdialog"
        title={title}
        description={description}
        onKeyDown={onKeyDown}
        onOpenAutoFocus={(e) => {
          e.preventDefault()
          ;(w.focus === 'action' ? actionRef : cancelRef).current?.focus()
        }}
      >
        {children}
        {progress?.error ? <Banner tone="error">{progress.error.message}</Banner> : null}
        <div className="flex justify-end gap-2">
          <Button ref={cancelRef} variant="ghost" onClick={cancel}>
            Cancel
          </Button>
          <Button
            ref={actionRef}
            variant={w.variant}
            disabled={pending || disabled}
            aria-keyshortcuts={ariaKeysOf(w.key)}
            onClick={confirm}
          >
            {action}
            {hints ? (
              <kbd data-hint aria-hidden className={look.buttonKeys}>
                {keysOf(w.key)}
              </kbd>
            ) : null}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
