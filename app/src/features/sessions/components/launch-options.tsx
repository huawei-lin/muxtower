import { useState } from 'react'
import { TriangleAlert } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import type { RuntimeInfo } from '@/lib/api/types'
import { AGENTS_OWN, AGENT_DEFAULT_LABEL, permissionMenu } from '@/lib/permission-modes'
import { Label } from '@/components/ui/label'
import { ink } from '@/components/ui/intents'

const CUSTOM_MODEL = '__custom__'

/** How a new session starts: its permission mode (the runtime's own list; by default what the daemon is set
 *  to, else the agent's own settings) and, under Advanced, concrete model, reasoning effort, and extra
 *  arguments. Warns of a mode that asks nothing or has no sandbox. */
export function LaunchOptions({
  runtime,
  headless = false,
  advancedOpen = false,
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
  advancedOpen?: boolean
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
  const label = (id: string) => (id === AGENTS_OWN ? AGENT_DEFAULT_LABEL : (modes.find((m) => m.id === id)?.label ?? id))

  const supportsModel = Boolean(runtime?.supports_model && onModel)
  const models = runtime?.models ?? []
  const defaultModel = runtime?.default_model ?? models[0]?.id ?? ''
  const shownModel = model ?? defaultModel
  const knownModels =
    defaultModel && !models.some((m) => m.id === defaultModel) ? [{ id: defaultModel, label: defaultModel }, ...models] : models
  const inList = knownModels.some((m) => m.id === shownModel)
  const showCustomInput = customModel || (knownModels.length > 0 && shownModel !== '' && !inList)
  const selectModelValue = showCustomInput ? CUSTOM_MODEL : shownModel || knownModels[0]?.id || CUSTOM_MODEL

  const efforts = onEffort ? (runtime?.effort_levels ?? []) : []
  const defaultEffort = runtime?.default_effort ?? efforts[0]?.id ?? ''
  const shownEffort = effort ?? defaultEffort
  const showAdvanced = !headless || supportsModel || efforts.length > 0

  return (
    <>
      {modes.length ? (
        <Label>
          Permission mode
          <Select value={shown} onChange={(e) => onMode(e.target.value === fallback ? null : e.target.value)} aria-label="Permission mode">
            <option value={AGENTS_OWN}>{label(AGENTS_OWN)}</option>
            {permissionMenu(modes, shown, fallback).map((m) => (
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
      {showAdvanced ? (
        <details className={ink.body} open={advancedOpen || undefined}>
          <summary className={ink.quiet}>Advanced</summary>
          <div className="mt-2 flex flex-col gap-3">
            {supportsModel || efforts.length ? (
              <div className={supportsModel && efforts.length ? 'grid grid-cols-1 gap-3 sm:grid-cols-2' : 'flex flex-col gap-3'}>
                {supportsModel ? (
                  <div className="flex flex-col gap-1.5">
                    {knownModels.length ? (
                      <>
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
                            {knownModels.map((m) => (
                              <option key={m.id} value={m.id}>
                                {m.label}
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
                      </>
                    ) : (
                      <Label>
                        Model
                        <Input
                          value={shownModel}
                          onChange={(e) => onModel?.(e.target.value)}
                          placeholder="Model ID or alias"
                          aria-label="Model"
                          className={ink.code}
                          spellCheck={false}
                          autoCapitalize="off"
                        />
                      </Label>
                    )}
                  </div>
                ) : null}
                {efforts.length ? (
                  <Label>
                    Effort
                    <Select value={shownEffort} onChange={(e) => onEffort?.(e.target.value)} aria-label="Effort">
                      {efforts.map((level) => (
                        <option key={level.id} value={level.id}>
                          {level.label}
                        </option>
                      ))}
                    </Select>
                  </Label>
                ) : null}
              </div>
            ) : null}
            {headless ? null : (
              <label className={`${ink.strong} flex flex-col gap-1.5`}>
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
            )}
          </div>
        </details>
      ) : null}
    </>
  )
}
