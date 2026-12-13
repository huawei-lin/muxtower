import type { ReactNode } from 'react'
import { FileLock2, RotateCcw } from 'lucide-react'
import { Fragment, useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Input, Textarea } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Segmented } from '@/components/ui/segmented'
import { Switch } from '@/components/ui/switch'
import type { SettingView } from '@/lib/api/types'
import { useChangeSettings, useMachineSettings } from '../api/use-settings'
import { ink, look } from '@/components/ui/intents'
import { Loading } from '@/components/ui/skeleton'

/** The settings in their sections, in the order the daemon lists them. */
export function sectionsOf(settings: SettingView[]): { section: string; settings: SettingView[] }[] {
  const sections = new Map<string, SettingView[]>()
  for (const s of settings) sections.set(s.section, [...(sections.get(s.section) ?? []), s])
  return [...sections].map(([section, list]) => ({ section, settings: list }))
}

/** A machine's feature settings. Each change is sent as it is made; one the config file sets is shown
 *  as set there and cannot be changed here; one that needs a restart says so until the daemon restarts. */
/** `extras`: more of a section, by its name, from other features (the voice dictionary under "Voice input"). */
export function SettingsForm({ daemonId, node, extras }: { daemonId: string; node?: string; extras?: Record<string, ReactNode> }) {
  const listed = useMachineSettings(daemonId, node)
  const change = useChangeSettings(daemonId, node)
  if (listed.error) return <Banner tone="error">{listed.error.message}</Banner>
  if (!listed.data) return <Loading />
  const { machine, settings } = listed.data
  const pending = settings.filter((s) => s.pending)
  const set = (key: string, value: unknown) => change.mutate({ [key]: value })

  return (
    <div className="flex flex-col gap-4">
      {pending.length ? (
        <Banner tone="warning">
          <RotateCcw />
          <span>
            {pending.length === 1 ? `${pending[0].label} applies` : `${pending.length} changes apply`} when muxtower restarts on {machine}:
            restart its service, or stop <code className={ink.code}>muxtower serve</code> and start it again.
          </span>
        </Banner>
      ) : null}
      {change.error ? <Banner tone="error">{change.error.message}</Banner> : null}
      {sectionsOf(settings).map(({ section, settings: list }) => (
        <section key={section} aria-label={section} className="flex flex-col gap-1">
          <h2 className={ink.eyebrow}>{section}</h2>
          <ul className={`${look.list} flex flex-col`}>
            {list.map((s) => (
              <SettingRow key={s.key} setting={s} busy={change.isPending} onChange={(value) => set(s.key, value)} />
            ))}
          </ul>
          {extras?.[section]}
        </section>
      ))}
      {/* A daemon that lists no such section (an older one) still shows what goes in it. */}
      {Object.entries(extras ?? {})
        .filter(([section, extra]) => extra && !settings.some((s) => s.section === section))
        .map(([section, extra]) => (
          <section key={section} aria-label={section} className="flex flex-col gap-1">
            <h2 className={ink.eyebrow}>{section}</h2>
            {extra}
          </section>
        ))}
    </div>
  )
}

function SettingRow({ setting: s, busy, onChange }: { setting: SettingView; busy: boolean; onChange: (value: unknown) => void }) {
  const locked = s.source === 'config_file'
  return (
    <li id={`setting-${s.key}`} className="flex flex-col gap-2 px-3 py-2 sm:flex-row sm:items-center sm:gap-4">
      <div className="min-w-0 flex-1">
        <p className={ink.body}>{s.label}</p>
        <p className={ink.meta}>
          {locked ? (
            <span className="inline-flex items-center gap-1">
              <FileLock2 className="size-3" aria-hidden /> Set by the config file (<code className={ink.code}>{s.key}</code>)
            </span>
          ) : (
            [s.help, s.pending ? 'applies after a restart' : null].filter(Boolean).join(' · ')
          )}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-1">
        <Control setting={s} disabled={locked || busy} onChange={onChange} />
        {s.source === 'app' ? (
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={`Back to the default for ${s.label}`}
            title="Back to the default"
            onClick={() => onChange(null)}
          >
            <RotateCcw />
          </Button>
        ) : null}
      </div>
    </li>
  )
}

function Control({ setting: s, disabled, onChange }: { setting: SettingView; disabled: boolean; onChange: (value: unknown) => void }) {
  if (s.kind === 'bool') return <Switch checked={Boolean(s.value)} disabled={disabled} onCheckedChange={onChange} aria-label={s.label} />
  if (s.kind === 'per_runtime') return <PerRuntimeControl setting={s} disabled={disabled} onChange={onChange} />
  if (s.kind === 'multiline') return <LongTextControl key={String(s.value)} setting={s} disabled={disabled} onChange={onChange} />
  if (s.kind === 'choice' && !disabled && s.choices.length > 5)
    // Many to pick from (voices): a list, not a row of buttons.
    return (
      <Select aria-label={s.label} value={String(s.value ?? '')} onChange={(e) => onChange(e.target.value)} className="w-56">
        {s.choices.map((c) => (
          <option key={c} value={c}>
            {c || 'by language'}
          </option>
        ))}
      </Select>
    )
  if (s.kind === 'choice')
    return disabled ? (
      <span className={ink.body}>{labelOf(s, String(s.value))}</span>
    ) : (
      <Segmented
        aria-label={s.label}
        value={String(s.value)}
        options={s.choices.map((c) => ({ value: c, label: labelOf(s, c) }))}
        onChange={onChange}
      />
    )
  return <TextControl key={String(s.value)} setting={s} disabled={disabled} onChange={onChange} />
}

/** What to show for one of a setting's choices: its label where the daemon gives one, else the choice. */
function labelOf(s: SettingView, choice: string): string {
  const i = s.choices.indexOf(choice)
  return (i >= 0 ? s.choice_labels?.[i] : undefined) || choice
}

/** A choice per runtime (its own permission modes); unset, its default (the agent's own settings for New
 *  sessions, the New sessions default for triggers). Each pick sends the whole mapping. A runtime shows by
 *  its label, or its name where the daemon gives none (an older one). */
function PerRuntimeControl({
  setting: s,
  disabled,
  onChange,
}: {
  setting: SettingView
  disabled: boolean
  onChange: (value: unknown) => void
}) {
  const value = (s.value ?? {}) as Record<string, string>
  const pick = (runtime: string, mode: string) => {
    const { [runtime]: _, ...rest } = value
    onChange(mode ? { ...rest, [runtime]: mode } : rest)
  }
  return (
    <div className="grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-1">
      {Object.entries(s.runtime_choices ?? {}).map(([runtime, modes]) => (
        <Fragment key={runtime}>
          <span className={ink.meta}>{s.runtime_labels?.[runtime] || runtime}</span>
          <Select
            aria-label={`${s.label}: ${s.runtime_labels?.[runtime] || runtime}`}
            value={value[runtime] ?? ''}
            disabled={disabled}
            onChange={(e) => pick(runtime, e.target.value)}
            className="w-48"
          >
            <option value="">the default</option>
            {modes.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </Select>
        </Fragment>
      ))}
    </div>
  )
}

/** A long text (a prompt), sent on leaving the box; empty, or Back to the default, gives the default. */
function LongTextControl({
  setting: s,
  disabled,
  onChange,
}: {
  setting: SettingView
  disabled: boolean
  onChange: (value: unknown) => void
}) {
  const shown = s.value === null || s.value === undefined ? '' : String(s.value)
  const [draft, setDraft] = useState(shown)
  return (
    <Textarea
      code
      rows={5}
      className="w-full sm:w-96"
      value={draft}
      placeholder={s.default === null || s.default === undefined ? 'default' : String(s.default)}
      disabled={disabled}
      aria-label={s.label}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={() => draft.trim() !== shown.trim() && onChange(draft.trim())}
    />
  )
}

/** A number or a text, sent once typed (Enter or leaving the box), not on every key. */
function TextControl({ setting: s, disabled, onChange }: { setting: SettingView; disabled: boolean; onChange: (value: unknown) => void }) {
  const shown = s.value === null || s.value === undefined ? '' : String(s.value)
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
      placeholder={s.default === null || s.default === undefined ? 'default' : String(s.default)}
      disabled={disabled}
      aria-label={s.label}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => e.key === 'Enter' && commit()}
    />
  )
}
