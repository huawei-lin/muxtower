import { useState } from 'react'
import { TriangleAlert } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import type { RuntimeInfo } from '@/lib/api/types'
import { AGENTS_OWN } from '../model/launch'
import { Label } from '@/components/ui/label'
import { ink } from '@/components/ui/intents'

const CUSTOM_MODEL = '__custom__'

/** How a new session starts: its model and reasoning effort (defaulting to the owner's last choice on this
 *  machine for this runtime, else the agent's own settings), its permission mode, and under Advanced, extra
 *  arguments. Warns of a mode that asks nothing or has no sandbox. */
export function LaunchOptions({
  runtime,
  headless = false,
  mode,
  onMode,
  model = null,
  onModel,
  effort = null,
  onEffort,
  extra,
  onExtra,
}: {
  runtime: RuntimeInfo | undefined
  headless?: boolean
  mode: string | null
  onMode: (mode: string | null) => void
  model?: string | null
  onModel?: (model: string | null) => void
  effort?: string | null
  onEffort?: (effort: string | null) => void
  extra: string
  onExtra: (extra: string) => void
}) {
  const [customModel, setCustomModel] = useState(false)
  const modes = headless ? [] : (runtime?.permission_modes ?? [])
  const fallback = runtime?.default_mode ?? AGENTS_OWN
  const shown = mode ?? fallback
  const dangerous = modes.find((m) => m.id === shown)?.dangerous
  const label = (id: string) =>
    id === AGENTS_OWN ? "Agent's default (from its own settings)" : (modes.find((m) => m.id === id)?.label ?? id)

  const supportsModel = Boolean(runtime?.supports_model && onModel)
  const models = runtime?.models ?? []
  const defaultModel = runtime?.default_model ?? ''
  const shownModel = model ?? defaultModel
  const knownModels =
    defaultModel && !models.some((m) => m.id === defaultModel) ? [{ id: defaultModel, label: defaultModel }, ...models] : models
  const inList = shownModel === '' || knownModels.some((m) => m.id === shownModel)
  const showCustomInput = customModel || (shownModel !== '' && !inList)
  const selectModelValue = showCustomInput ? CUSTOM_MODEL : shownModel

  const efforts = onEffort ? (runtime?.effort_levels ?? []) : []
  const defaultEffort = runtime?.default_effort ?? ''
  const shownEffort = effort ?? defaultEffort

  return (
    <>
      {supportsModel || efforts.length ? (
        <div className={supportsModel && efforts.length ? 'grid grid-cols-1 gap-3 sm:grid-cols-2' : 'flex flex-col gap-3'}>
          {supportsModel ? (
            <div className="flex flex-col gap-1.5">
              <Label>
                Model
                <Select
                  value={selectModelValue}
                  onChange={(e) => {
                    const value = e.target.value
                    if (value === CUSTOM_MODEL) {
                      setCustomModel(true)
                      onModel?.(shownModel)
                    } else {
                      setCustomModel(false)
                      onModel?.(value)
                    }
                  }}
                  aria-label="Model"
                >
                  <option value="">Agent&apos;s default</option>
                  {knownModels.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                      {m.id === defaultModel ? ' (last used)' : ''}
                    </option>
                  ))}
                  <option value={CUSTOM_MODEL}>Custom…</option>
                </Select>
              </Label>
              {showCustomInput ? (
                <Input
                  value={shownModel}
                  onChange={(e) => onModel?.(e.target.value)}
                  placeholder="Model ID or alias"
                  aria-label="Custom model"
                  className={ink.code}
                  spellCheck={false}
                  autoCapitalize="off"
                />
              ) : null}
            </div>
          ) : null}
          {efforts.length ? (
            <Label>
              Effort
              <Select value={shownEffort} onChange={(e) => onEffort?.(e.target.value)} aria-label="Effort">
                <option value="">Agent&apos;s default</option>
                {efforts.map((level) => (
                  <option key={level.id} value={level.id}>
                    {level.label}
                    {level.id === defaultEffort ? ' (last used)' : ''}
                  </option>
                ))}
              </Select>
            </Label>
          ) : null}
        </div>
      ) : null}
      {modes.length ? (
        <Label>
          Permission mode
          <Select value={shown} onChange={(e) => onMode(e.target.value === fallback ? null : e.target.value)} aria-label="Permission mode">
            <option value={AGENTS_OWN}>{label(AGENTS_OWN)}</option>
            {modes.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
                {m.id === fallback ? ' (this daemon’s default)' : ''}
              </option>
            ))}
          </Select>
        </Label>
      ) : null}
      {dangerous ? (
        <Banner tone="warning">
          <TriangleAlert />
          <span>
            {label(shown)}: it runs commands without asking you. Only where a mistake costs nothing (a container, a throwaway checkout).
          </span>
        </Banner>
      ) : null}
      {headless ? null : (
        <details className={ink.body}>
          <summary className={ink.quiet}>Advanced</summary>
          <label className={`${ink.strong} mt-2 flex flex-col gap-1.5`}>
            Extra arguments <span className={ink.aside}>for {runtime?.binary ?? 'the agent'}, after the daemon&apos;s defaults</span>
            <Input
              value={extra}
              onChange={(e) => onExtra(e.target.value)}
              placeholder="--model opus"
              className={ink.code}
              spellCheck={false}
              autoCapitalize="off"
            />
          </label>
        </details>
      )}
    </>
  )
}
