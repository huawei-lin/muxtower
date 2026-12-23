import { SlidersHorizontal } from 'lucide-react'
import { useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button, ICON_BUTTON_SIZE, type ControlSize } from '@/components/ui/button'
import { Dialog, DialogContent, DialogTrigger } from '@/components/ui/dialog'
import { ink } from '@/components/ui/intents'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import type { Session } from '@/lib/api/types'
import { useNodes } from '@/lib/daemons/use-nodes'
import { AGENTS_OWN } from '@/lib/permission-modes'
import { useReconfigureSession, useRuntimes } from '../api/use-session-mutations'
import { splitArgs } from '../model/launch'
import { LaunchOptions } from './launch-options'

function formatExtraArgs(args: string[] | undefined): string {
  return (args ?? []).map((arg) => (/[\s"'\\]/.test(arg) ? `"${arg.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"` : arg)).join(' ')
}

function optionsSummary(session: Session): string {
  const parts = [session.runtime_label ?? session.runtime, session.permission_mode, session.model, session.effort].filter(Boolean)
  return parts.length ? `Session options (${parts.join(' · ')})` : 'Session options'
}

/** Session header button + dialog to change launch options (agent runtime, permission mode, model, effort,
 *  extra args) mid-session. Restarts live sessions in place while resuming or handing off conversation
 *  context, or updates sleeping sessions in place for their next wake. */
export function SessionOptionsButton({ daemonId, session, size = 'sm' }: { daemonId: string; session: Session; size?: ControlSize }) {
  const [open, setOpen] = useState(false)
  const [selectedRuntime, setSelectedRuntime] = useState<string>(session.runtime)
  const [mode, setMode] = useState<string | null>(null)
  const [model, setModel] = useState<string | null>(null)
  const [effort, setEffort] = useState<string | null>(null)
  const [extra, setExtra] = useState('')

  const nodes = useNodes(daemonId, open && Boolean(session.node))
  const here = useRuntimes(daemonId, open && !session.node)
  const runtimes = session.node ? (nodes.data?.find((n) => n.name === session.node)?.runtimes ?? []) : (here.data ?? [])
  const runtime = runtimes.find((r) => r.name === selectedRuntime) ?? runtimes.find((r) => r.name === session.runtime)
  const currentRuntime = runtimes.find((r) => r.name === session.runtime)
  const reconfigure = useReconfigureSession(daemonId, session.id)

  const switching = Boolean(runtime && runtime.name !== session.runtime)
  const resumesPrior = switching && Boolean(runtime && session.runtime_history?.includes(runtime.name))
  const syncing = session.handoff_status === 'syncing'
  const busy = (!session.sleeping && session.state === 'busy') || syncing
  const title = optionsSummary(session)

  const handleOpenChange = (next: boolean) => {
    if (next) {
      reconfigure.reset()
      setSelectedRuntime(session.runtime)
      setMode(session.permission_mode ?? AGENTS_OWN)
      setModel(session.model ?? null)
      setEffort(session.effort ?? null)
      setExtra(formatExtraArgs(session.extra_args))
    }
    setOpen(next)
  }

  const handleRuntimeChange = (nextRuntime: string) => {
    setSelectedRuntime(nextRuntime)
    if (nextRuntime === session.runtime) {
      setMode(session.permission_mode ?? AGENTS_OWN)
      setModel(session.model ?? null)
      setEffort(session.effort ?? null)
      setExtra(formatExtraArgs(session.extra_args))
    } else {
      const target = runtimes.find((r) => r.name === nextRuntime)
      setMode(target?.default_mode ?? AGENTS_OWN)
      setModel(null)
      setEffort(null)
      setExtra('')
    }
  }

  const apply = () => {
    if (reconfigure.isPending || busy || !runtime) return
    const fallbackMode = runtime.default_mode ?? AGENTS_OWN
    const chosenMode = mode ?? fallbackMode
    const chosenModel = runtime.supports_model
      ? (model ?? runtime.default_model ?? runtime.models?.[0]?.id ?? '').trim() || AGENTS_OWN
      : undefined
    const chosenEffort = runtime.effort_levels?.length
      ? (effort ?? runtime.default_effort ?? runtime.effort_levels[0]?.id ?? '').trim() || AGENTS_OWN
      : undefined
    reconfigure.mutate(
      {
        ...(switching ? { runtime: runtime.name } : {}),
        ...(runtime.permission_modes?.length ? { permission_mode: chosenMode } : {}),
        ...(chosenModel !== undefined ? { model: chosenModel } : {}),
        ...(chosenEffort !== undefined ? { effort: chosenEffort } : {}),
        args: splitArgs(extra),
      },
      { onSuccess: () => setOpen(false) },
    )
  }

  const currentLabel = currentRuntime?.label ?? session.runtime_label ?? session.runtime
  const targetLabel = runtime?.label ?? selectedRuntime
  const hint = session.sleeping
    ? switching
      ? `Saves the switch to ${targetLabel}; context will sync automatically the next time this session wakes.`
      : 'Saved immediately and applied the next time this sleeping session wakes.'
    : switching
      ? resumesPrior
        ? `Switches to ${targetLabel}, resumes its previous thread in this session, and syncs the new turns from ${currentLabel}.`
        : `Switches to ${targetLabel} in place and syncs this session’s conversation context from ${currentLabel}.`
      : 'Restarts the agent in place and resumes this conversation with the new options.'

  const submitLabel = reconfigure.isPending
    ? session.sleeping
      ? 'Saving…'
      : switching
        ? 'Switching…'
        : 'Restarting…'
    : session.sleeping
      ? 'Save'
      : switching
        ? 'Switch & sync'
        : 'Apply & restart'

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogTrigger asChild>
        <Button variant="ghost" size={ICON_BUTTON_SIZE[size]} aria-label="Session options" title={title}>
          <SlidersHorizontal aria-hidden />
        </Button>
      </DialogTrigger>
      <DialogContent title="Session options" description={session.name}>
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            apply()
          }}
        >
          {busy ? (
            <Banner tone="warning">
              {syncing
                ? 'This session is currently syncing context after an agent switch. Wait for it to finish before changing options.'
                : 'This session is currently working. Interrupt it or wait for it to finish before applying new options.'}
            </Banner>
          ) : (
            <p className={ink.hint}>{hint}</p>
          )}
          {runtimes.length > 1 ? (
            <Label>
              Agent
              <Select value={runtime?.name ?? selectedRuntime} onChange={(e) => handleRuntimeChange(e.target.value)} aria-label="Agent">
                {runtimes.map((r) => {
                  const seenBefore = r.name !== session.runtime && Boolean(session.runtime_history?.includes(r.name))
                  return (
                    <option key={r.name} value={r.name}>
                      {r.label}
                      {r.name === session.runtime ? ' (current)' : seenBefore ? ' (resume previous)' : ''}
                    </option>
                  )
                })}
              </Select>
            </Label>
          ) : null}
          <LaunchOptions
            key={runtime?.name ?? 'none'}
            runtime={runtime}
            advancedOpen
            mode={mode}
            onMode={setMode}
            model={model}
            onModel={setModel}
            effort={effort}
            onEffort={setEffort}
            extra={extra}
            onExtra={setExtra}
          />
          {reconfigure.isError ? <Banner tone="error">{reconfigure.error.message}</Banner> : null}
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" variant="ghost" disabled={reconfigure.isPending} onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={reconfigure.isPending || busy || !runtime}>
              {submitLabel}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
