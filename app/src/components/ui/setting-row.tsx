import { Lock, RotateCcw } from 'lucide-react'
import { useId, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { landingRing } from './landing'
import { Button, ICON_BUTTON_SIZE, type ControlSize } from './button'
import { ink, look } from './intents'

/** Where a setting applies, said only in a group that holds both kinds (`SettingGroup` of a mixed group). */
export type SettingScope = 'device' | 'all'
const SCOPE_WORDS: Record<SettingScope, string> = { device: 'this device', all: 'all devices' }

/**
 * One setting: its label and a line of help on the left, its control right-aligned; in a `SettingGroup`, one
 * of the rows its hairlines rule apart. `wide`: a control that needs the row's width (a multi-line text, one
 * sub-row per runtime) goes under the label while the group is narrower than 28rem, and beside it from there.
 *
 * Its states: `changed` (set here, not the default) offers ↺ "Back to the default", while the control can be used; `locked` (set by the config
 * file) shows a lock and that key, and disables the control, which still shows the value; `scope` says where it
 * applies; `disabled` disables the control and says why under the help; `error` says what went wrong with a change. `id` names the row
 * (`data-setting`, and the element id `setting-<id>` a link's hash lands on), where a search lands. Not `ListRow`'s look: a session's row is picked; this one holds a
 * control.
 */
export function SettingRow({
  id,
  label,
  help,
  children,
  wide = false,
  changed,
  locked,
  scope,
  disabled,
  error,
  size = 'sm',
}: {
  id?: string
  label: string
  help?: ReactNode
  /** The control. */
  children: ReactNode
  wide?: boolean
  /** Set here: what puts it back to its default. */
  changed?: { onReset: () => void }
  /** Set by the config file: the key it is set under there. */
  locked?: { configKey: string }
  scope?: SettingScope
  /** Why the control cannot be used now. */
  disabled?: string
  /** What went wrong with the last change, said under the row (announced). */
  error?: string
  /** The reset button's size, from `useControlSize`. */
  size?: ControlSize
}) {
  const lockedWords = locked ? `Set by the config file (${locked.configKey})` : undefined
  const off = Boolean(locked || disabled)
  const idBase = useId()
  const helpId = help ? `${idBase}-help` : undefined
  const whyId = lockedWords || disabled ? `${idBase}-why` : undefined
  return (
    <div
      id={id ? `setting-${id}` : undefined}
      data-setting={id}
      data-changed={changed && !off ? '' : undefined}
      data-locked={locked ? '' : undefined}
      className={cn('flex gap-x-3 gap-y-2 px-3 py-2', landingRing, wide ? 'flex-col @md:flex-row @md:items-center' : 'items-center')}
    >
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <div className="flex min-w-0 items-center gap-1.5">
          <span className={ink.label}>{label}</span>
          {scope ? <span className={look.tag}>{SCOPE_WORDS[scope]}</span> : null}
        </div>
        {help ? (
          <span id={helpId} className={ink.meta}>
            {help}
          </span>
        ) : null}
        {lockedWords ? (
          <span id={whyId} className={cn(ink.meta, 'flex items-center gap-1')}>
            <Lock aria-hidden className="size-3" />
            {lockedWords}
          </span>
        ) : null}
        {disabled && !locked ? (
          <span id={whyId} className={ink.meta}>
            {disabled}
          </span>
        ) : null}
        {error ? (
          <span role="alert" className={ink.noteDanger}>
            {error}
          </span>
        ) : null}
      </div>
      <div className={cn('flex items-center justify-end gap-1', wide && 'min-w-0 @md:max-w-[60%]')}>
        {changed && !off ? (
          <Button
            variant="ghost"
            size={ICON_BUTTON_SIZE[size]}
            aria-label={`Back to the default: ${label}`}
            title="Back to the default"
            onClick={changed.onReset}
          >
            <RotateCcw />
          </Button>
        ) : null}
        <fieldset
          disabled={off}
          aria-label={label}
          aria-describedby={[helpId, whyId].filter(Boolean).join(' ') || undefined}
          className={cn('m-0 flex min-w-0 border-0 p-0', wide ? 'flex-1' : 'justify-end')}
        >
          {children}
        </fieldset>
      </div>
    </div>
  )
}
