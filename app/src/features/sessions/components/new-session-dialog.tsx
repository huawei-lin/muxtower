import { useNavigate } from '@tanstack/react-router'
import { Plus } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { ApiError, createDaemonClient } from '@/lib/api/client'
import { useDaemonMe } from '@/features/daemons/api/use-daemon-me'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogTrigger } from '@/components/ui/dialog'
import { Input, Textarea } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import { usePairedDaemons } from '@/lib/daemons/store'
import { useNodes } from '@/lib/daemons/use-nodes'
import { useCreateSession, useRuntimes } from '../api/use-session-mutations'
import { useNewSessionPrefs } from '../store'
import { AgentMark } from './agent-mark'
import { NewSessionDirectory, useNewSessionDirectory } from './new-session-directory'
import { splitArgs } from '../model/launch'
import { SessionLaunchError } from './session-launch-error'
import { LaunchOptions } from './launch-options'
import { Label } from '@/components/ui/label'
import { chip } from '@/components/ui/chip'
import { ink } from '@/components/ui/intents'
import { matchesPresetFolder, type NewSessionPreset } from '../model/new-here'
export type { NewSessionPreset }

/** Starts a session on a daemon or its node, optionally prefilled from a folder, session or project. */
export function NewSessionDialog({
  trigger,
  preset,
  open: shown,
  onOpenChange,
}: {
  trigger?: ReactNode
  preset?: NewSessionPreset
  open?: boolean
  onOpenChange?: (open: boolean) => void
}) {
  const daemons = usePairedDaemons()
  const [opened, setOpened] = useState(false)
  const open = shown ?? opened
  const [daemonId, setDaemonId] = useState<string>(preset?.daemonId ?? '')
  const [nodeName, setNodeName] = useState<string | null>(preset?.node ?? null)
  const [role, setRole] = useState('')
  const [launchDaemonId, setLaunchDaemonId] = useState<string>()
  const current = daemons.find((d) => d.id === daemonId) ?? daemons[0]
  const nodes = (useNodes(current?.id ?? '', open && !!current).data ?? []).filter((n) => n.online)
  const node = nodes.find((n) => n.name === nodeName) ?? null
  const here = useRuntimes(current?.id ?? '', open && !!current)
  const runtimes = node ? { data: node.runtimes } : here
  const create = useCreateSession(current?.id ?? '')
  const setOpen = (value: boolean) => {
    if (!value) {
      create.reset()
      setMode(null)
      setModel(null)
      setEffort(null)
    }
    if (onOpenChange) onOpenChange(value)
    else setOpened(value)
  }
  const navigate = useNavigate()
  const lastRuntime = useNewSessionPrefs((s) => s.runtime)
  const rememberRuntime = useNewSessionPrefs((s) => s.setRuntime)
  const [picked, setRuntime] = useState<string | null>(null)
  // the agent picked here, else the preset's or the one started last, as long as this computer has it
  const available = (runtimes.data ?? []).filter((r) => r.available).map((r) => r.name)
  const preferred = preset?.runtime ?? lastRuntime
  const runtime =
    picked ??
    (available.includes(preferred) || !available.length ? preferred : available.includes(lastRuntime) ? lastRuntime : available[0])
  const [name, setName] = useState('')
  const [prompt, setPrompt] = useState('')
  const [pickedAccount, setAccountId] = useState<string | null | undefined>(undefined)
  const [headless, setHeadless] = useState(Boolean(preset?.headless))
  const [mode, setMode] = useState<string | null>(null)
  const [model, setModel] = useState<string | null>(null)
  const [effort, setEffort] = useState<string | null>(null)
  const [extra, setExtra] = useState('')
  const selectedRuntime = runtimes.data?.find((r) => r.name === runtime)
  const canRunHeadless = Boolean(selectedRuntime?.headless)
  const asHeadless = headless && canRunHeadless
  const me = useDaemonMe(current?.id ?? '')
  const accounts = asHeadless ? [] : ((nodeName ? node?.accounts : me.data?.accounts) ?? []).filter((a) => a.runtime === runtime)
  const presetAccount =
    pickedAccount === undefined && preset?.account
      ? (accounts.find((account) => account.id === preset.account || account.label === preset.account)?.id ?? null)
      : null
  const accountId = pickedAccount === undefined ? presetAccount : pickedAccount
  const accountUnavailable =
    pickedAccount !== undefined && pickedAccount !== null && !accounts.some((account) => account.id === pickedAccount)
  // The machine's default folder: shown in the empty field, and where it starts if left empty.
  const home = (nodeName ? node?.home_folder : me.data?.home_folder) ?? null
  const fallback = nodeName ? node?.default_folder : me.data?.default_folder
  const directory = useNewSessionDirectory(preset?.cwd ?? '', home)
  const places = current?.id === preset?.daemonId && nodeName === preset?.node ? preset?.places : undefined
  const activeProject = preset?.project && matchesPresetFolder(directory.cwd, home, preset) ? preset.project : undefined
  const changeComputer = (name: string | null) => {
    directory.setCwd(directory.cwd)
    setNodeName(name)
    setAccountId(null)
    setMode(null)
    setModel(null)
    setEffort(null)
  }

  if (!current) return null
  const computer = nodeName ? (node?.label ?? nodeName) : "the daemon's machine"
  const isMissingDir = create.isError && create.error instanceof ApiError && create.error.conflict?.code === 'directory_missing'
  const sameLaunchTarget =
    launchDaemonId === current.id &&
    (create.variables?.node ?? null) === (node?.name ?? null) &&
    (create.variables?.cwd ?? null) === (directory.cwd.trim() || null)
  const showError = create.isError && (!isMissingDir || sameLaunchTarget)

  const startSession = (createCwd = false) => {
    if (create.isPending || (nodeName && !node) || accountUnavailable) return
    setLaunchDaemonId(current.id)
    const chosenModel = selectedRuntime?.supports_model
      ? (model ?? selectedRuntime.default_model ?? selectedRuntime.models?.[0]?.id ?? '').trim()
      : undefined
    const chosenEffort = selectedRuntime?.effort_levels?.length
      ? (effort ?? selectedRuntime.default_effort ?? selectedRuntime.effort_levels[0]?.id ?? '').trim()
      : undefined
    create.mutate(
      {
        runtime, cwd: directory.cwd.trim() || null, name: name.trim() || null, headless: asHeadless, node: node?.name ?? null,
        ...(accountId ? { account_id: accountId } : {}),
        ...(createCwd ? { create_cwd: true } : {}),
        ...(chosenModel ? { model: chosenModel } : {}),
        ...(chosenEffort ? { effort: chosenEffort } : {}),
        permission_mode: asHeadless ? null : mode, args: asHeadless ? [] : splitArgs(extra), prompt: prompt.trim() || null,
      }, // prettier-ignore
      {
        onSuccess: async (session) => {
          // Its project only when it was set; one worked out (git, a folder) the new session works out itself.
          if (activeProject && (preset?.setProject || role.trim())) {
            const body = {
              rename_project: false,
              ...(preset?.setProject ? { project: activeProject } : {}),
              ...(role.trim() ? { role: role.trim() } : {}),
            }
            await createDaemonClient(current).PUT('/v1/sessions/{session_id}/team', {
              params: { path: { session_id: session.id } },
              body,
            })
          }
          rememberRuntime(runtime)
          setOpen(false)
          void navigate({ to: '/d/$daemonId/s/$sessionId', params: { daemonId: current.id, sessionId: session.id }, search: true })
        },
      },
    )
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      {preset && !trigger ? null : (
        <DialogTrigger asChild>
          {trigger ?? (
            <Button size="sm">
              <Plus /> New session
            </Button>
          )}
        </DialogTrigger>
      )}
      <DialogContent
        title="New session"
        description={
          asHeadless
            ? `Starts an agent without a terminal on ${computer}: talk to it here.`
            : `Starts an agent in a tmux session on ${computer}.`
        }
      >
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault()
            startSession()
          }}
        >
          {daemons.length > 1 ? (
            <fieldset className="flex flex-col gap-1.5">
              <legend className={`${ink.label} mb-1.5`}>Daemon</legend>
              <div className="flex flex-wrap gap-2">
                {daemons.map((d) => (
                  <Button
                    key={d.id}
                    variant="plain"
                    aria-pressed={d.id === current?.id}
                    className={chip({ kind: 'choice' })}
                    onClick={() => {
                      setDaemonId(d.id)
                      changeComputer(null)
                    }}
                  >
                    {d.name}
                  </Button>
                ))}
              </div>
            </fieldset>
          ) : null}
          {nodes.length || nodeName ? (
            <fieldset className="flex flex-col gap-1.5">
              <legend className={`${ink.label} mb-1.5`}>Computer</legend>
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="plain"
                  aria-pressed={nodeName === null}
                  className={chip({ kind: 'choice' })}
                  onClick={() => changeComputer(null)}
                >
                  {me.data?.machine_label ?? current?.name}
                </Button>
                {nodes.map((n) => (
                  <Button
                    key={n.name}
                    variant="plain"
                    aria-pressed={n.name === node?.name}
                    className={chip({ kind: 'choice' })}
                    onClick={() => changeComputer(n.name)}
                  >
                    {n.label ?? n.name}
                  </Button>
                ))}
              </div>
            </fieldset>
          ) : null}
          <fieldset>
            <legend className={`${ink.label} mb-1.5`}>Agent</legend>
            <div className="flex flex-wrap gap-2">
              {(runtimes.data ?? []).map((r) => (
                <Button
                  key={r.name}
                  variant="plain"
                  aria-pressed={r.name === runtime}
                  disabled={!r.available}
                  title={r.available ? undefined : `${r.binary} is not installed on this daemon`}
                  className={chip({ kind: 'logoChoice' })}
                  onClick={() => {
                    if (r.name !== runtime) {
                      setAccountId(null)
                      setMode(null)
                      setModel(null)
                      setEffort(null)
                    }
                    setRuntime(r.name)
                  }}
                >
                  <AgentMark
                    decorative
                    agent={r.label || r.name}
                    mark={r.icon ? { daemonId: current.id, id: r.icon, runtime: r.name } : null}
                  />
                  {r.label || r.name}
                </Button>
              ))}
            </div>
          </fieldset>
          {canRunHeadless ? (
            <label className={`${ink.label} flex items-center justify-between gap-3`}>
              <span className="flex flex-col">
                Headless
                <span className={ink.aside}>No terminal; its approvals and replies come here</span>
              </span>
              <Switch
                checked={headless}
                onCheckedChange={(value) => {
                  setHeadless(value)
                  setAccountId(null)
                }}
                aria-label="Headless"
              />
            </label>
          ) : null}
          {accounts.length ? (
            <fieldset>
              <legend className={`${ink.label} mb-1.5`}>Account</legend>
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="plain"
                  aria-pressed={accountId === null}
                  className={chip({ kind: 'choice' })}
                  onClick={() => setAccountId(null)}
                >
                  Default
                </Button>
                {accounts.map((account) => (
                  <Button
                    key={account.id}
                    variant="plain"
                    aria-pressed={accountId === account.id}
                    className={chip({ kind: 'choice' })}
                    onClick={() => setAccountId(account.id)}
                  >
                    {account.label}
                  </Button>
                ))}
              </div>
            </fieldset>
          ) : null}
          {accountUnavailable ? (
            <Banner tone="warning">
              The selected account is no longer available.{' '}
              <Button variant="link" size={null} onClick={() => setAccountId(null)}>
                Use Default
              </Button>
            </Banner>
          ) : null}
          <NewSessionDirectory
            directory={directory}
            daemonId={current.id}
            node={nodeName}
            home={home}
            fallback={fallback}
            places={places}
          />
          <Label>
            Name <span className={ink.aside}>optional, defaults to the directory name</span>
            <Input value={name} onChange={(e) => setName(e.target.value)} />
          </Label>
          {activeProject ? (
            <Label>
              Role in {activeProject} <span className={ink.aside}>optional</span>
              <Input value={role} onChange={(e) => setRole(e.target.value)} placeholder="e.g. reviewer" />
            </Label>
          ) : null}
          <LaunchOptions
            key={`${current.id}:${nodeName ?? ''}:${runtime}`}
            runtime={selectedRuntime}
            headless={asHeadless}
            mode={mode}
            onMode={setMode}
            model={model}
            onModel={setModel}
            effort={effort}
            onEffort={setEffort}
            extra={extra}
            onExtra={setExtra}
          />
          {/* Last: with the place chosen ahead (a preset with a folder), only this is left to type; Enter starts it. */}
          <Label>
            First message <span className={ink.aside}>optional, sent once it has started</span>
            <Textarea
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              autoFocus={Boolean(preset?.cwd)}
              placeholder="What it should do"
              onKeyDown={(e) => {
                const picking = e.nativeEvent.isComposing || e.keyCode === 229
                if (e.key !== 'Enter' || e.shiftKey || picking) return
                e.preventDefault()
                e.currentTarget.form?.requestSubmit()
              }}
            />
          </Label>
          {showError ? (
            <SessionLaunchError
              error={create.error}
              daemonId={launchDaemonId}
              node={create.variables?.node}
              home={home}
              onCreateDirectory={() => startSession(true)}
              onDismissCreateDirectory={() => create.reset()}
            />
          ) : null}
          <Button type="submit" disabled={create.isPending || accountUnavailable || (!!nodeName && !node)}>
            {create.isPending ? 'Starting…' : 'Start'}
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  )
}
