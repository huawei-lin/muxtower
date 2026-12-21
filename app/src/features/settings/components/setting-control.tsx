import { Fragment, useState } from 'react'
import { ink } from '@/components/ui/intents'
import { Input, Textarea } from '@/components/ui/input'
import { Segmented } from '@/components/ui/segmented'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { AGENTS_OWN, AGENT_DEFAULT_LABEL, permissionMenu } from '@/lib/permission-modes'
import type { SettingView } from '@/lib/api/types'

type Change = (value: unknown) => void

/** The most choices drawn as a row of buttons; more are a list. */
export const SEGMENTED_MAX = 3

/** Whether a view's control needs the row's width (it stacks under its label on a narrow page). */
const INLINE_CHOICE_CHARS = 16 // a row of choice buttons whose labels say more than this goes under its label when narrow

/** A control that goes under its label on a narrow width (`SettingRow` wide): a long text, a list per runtime, and a
 *  row of choice buttons with long labels ("When it needs me · Like any session · Silent"), which beside its label
 *  on a phone left that label a word a line. Short ones (ask · auto · off) stay beside it. */
export const isWide = (s: SettingView) =>
  s.kind === 'multiline' ||
  s.kind === 'per_runtime' ||
  (s.kind === 'choice' &&
    s.switch_off == null &&
    s.choices.length <= SEGMENTED_MAX &&
    s.choices.reduce((n, c) => n + labelOf(s, c).length, 0) > INLINE_CHOICE_CHARS)

/** What to show for one of a setting's choices: its label where the daemon gives one, else the choice. */
export function labelOf(s: SettingView, choice: string): string {
  const i = s.choices.indexOf(choice)
  return (i >= 0 ? s.choice_labels?.[i] : undefined) || choice
}

/**
 * A server setting's control, by its kind: a switch (`bool`, or a choice with a `switch_off`: on, the other
 * choices beside it), a row of buttons for up to three choices and a list for more, a select per runtime, a
 * text box (sent on Enter or on leaving it) or a long text (sent on leaving it). A locked or disabled row
 * disables it through its fieldset (`SettingRow`); `busy` while a change is on its way.
 */
export function SettingControl({ setting: s, busy, onChange }: { setting: SettingView; busy: boolean; onChange: Change }) {
  if (s.kind === 'bool') return <Switch checked={Boolean(s.value)} disabled={busy} onCheckedChange={onChange} aria-label={s.label} />
  if (s.kind === 'choice' && s.switch_off != null) return <SwitchedChoice setting={s} busy={busy} onChange={onChange} />
  if (s.kind === 'per_runtime') return <PerRuntimeControl setting={s} busy={busy} onChange={onChange} />
  if (s.kind === 'multiline') return <LongTextControl key={String(s.value)} setting={s} busy={busy} onChange={onChange} />
  if (s.kind === 'choice') return <ChoiceControl setting={s} choices={s.choices} busy={busy} onChange={onChange} />
  return <TextControl key={JSON.stringify(s.value)} setting={s} busy={busy} onChange={onChange} />
}

function ChoiceControl({
  setting: s,
  choices,
  busy,
  onChange,
}: {
  setting: SettingView
  choices: string[]
  busy: boolean
  onChange: Change
}) {
  if (choices.length > SEGMENTED_MAX)
    return (
      <Select
        aria-label={s.label}
        value={String(s.value ?? '')}
        disabled={busy}
        onChange={(e) => onChange(e.target.value)}
        className="w-48"
      >
        {choices.map((c) => (
          <option key={c} value={c}>
            {labelOf(s, c) || 'by language'}
          </option>
        ))}
      </Select>
    )
  return (
    <Segmented
      aria-label={s.label}
      value={String(s.value)}
      options={choices.map((c) => ({ value: c, label: labelOf(s, c) }))}
      onChange={(value) => !busy && onChange(value)}
    />
  )
}

/** A choice one of whose values means off (`switch_off`): a switch, and while on, which of the others. Turning it
 *  on picks the daemon's `switch_on`, else the first other choice. */
function SwitchedChoice({ setting: s, busy, onChange }: { setting: SettingView; busy: boolean; onChange: Change }) {
  const off = s.switch_off as string
  const on = s.value !== off && s.value != null
  const others = s.choices.filter((c) => c !== off)
  return (
    <span className="flex flex-wrap items-center justify-end gap-2">
      {on && others.length > 1 ? <ChoiceControl setting={s} choices={others} busy={busy} onChange={onChange} /> : null}
      <Switch
        checked={on}
        disabled={busy || (!on && !others.length)}
        aria-label={s.label}
        onCheckedChange={(next) => onChange(next ? (s.switch_on ?? others[0]) : off)}
      />
    </span>
  )
}

/** A choice per runtime (its own permission modes); unset, its default. Each pick sends the whole mapping. */
function PerRuntimeControl({ setting: s, busy, onChange }: { setting: SettingView; busy: boolean; onChange: Change }) {
  const launch = s.key === 'launch.mode'
  const value = (s.value ?? {}) as Record<string, string>
  const pick = (runtime: string, mode: string) => {
    const { [runtime]: _, ...rest } = value
    onChange(mode ? { ...rest, [runtime]: mode } : rest)
  }
  return (
    <div className="grid w-full grid-cols-[auto_1fr] items-center gap-x-3 gap-y-1">
      {Object.entries(s.runtime_choices ?? {}).map(([runtime, ids]) => {
        if (!ids.length) return null
        const selected = value[runtime] ?? ''
        const modes = s.runtime_modes?.[runtime] ?? ids.map((id) => ({ id, label: id, dangerous: false }))
        return (
          <Fragment key={runtime}>
            <span className={ink.meta}>{s.runtime_labels?.[runtime] || runtime}</span>
            <Select
              aria-label={`${s.label}: ${s.runtime_labels?.[runtime] || runtime}`}
              value={launch && selected === AGENTS_OWN ? '' : selected}
              disabled={busy}
              onChange={(e) => pick(runtime, e.target.value)}
            >
              <option value="">{launch ? AGENT_DEFAULT_LABEL : 'the default'}</option>
              {permissionMenu(modes, selected).map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label}
                </option>
              ))}
            </Select>
          </Fragment>
        )
      })}
    </div>
  )
}

/** A long text (a prompt), sent on leaving the box; empty, or Back to the default, gives the default. */
function LongTextControl({ setting: s, busy, onChange }: { setting: SettingView; busy: boolean; onChange: Change }) {
  const shown = s.value === null || s.value === undefined ? '' : String(s.value)
  const [draft, setDraft] = useState(shown)
  return (
    <Textarea
      code
      rows={5}
      className="w-full"
      value={draft}
      placeholder={s.default === null || s.default === undefined ? 'default' : String(s.default)}
      disabled={busy}
      aria-label={s.label}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={() => draft.trim() !== shown.trim() && onChange(draft.trim())}
    />
  )
}

/** Arguments as a shell line (the daemon splits what is sent back as a shell would): one with a space or a quote
 *  in single quotes. */
export const argsLine = (args: unknown[]) =>
  args.map((a) => (/[\s'"\\]/.test(String(a)) ? `'${String(a).replaceAll("'", "'\\''")}'` : String(a))).join(' ')

/** A number or a text, sent once typed (Enter or leaving the box), not on every key. */
function TextControl({ setting: s, busy, onChange }: { setting: SettingView; busy: boolean; onChange: Change }) {
  const shown = s.value === null || s.value === undefined ? '' : Array.isArray(s.value) ? argsLine(s.value) : String(s.value)
  const [draft, setDraft] = useState(shown)
  const commit = () => {
    if (draft.trim() === shown) return
    onChange(s.kind === 'number' ? (draft.trim() === '' ? null : Number(draft)) : draft.trim())
  }
  return (
    <Input
      className="h-8 w-40"
      inputMode={s.kind === 'number' ? 'decimal' : undefined}
      value={draft}
      placeholder={
        s.default == null || (Array.isArray(s.default) && !s.default.length)
          ? 'default'
          : Array.isArray(s.default)
            ? argsLine(s.default)
            : String(s.default)
      }
      disabled={busy}
      aria-label={s.label}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => e.key === 'Enter' && commit()}
    />
  )
}
