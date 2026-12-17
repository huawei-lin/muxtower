import { useQueryClient } from '@tanstack/react-query'
import { ArrowUpCircle, RefreshCw } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { Spinner } from '@/components/ui/indicators'
import { ink, look } from '@/components/ui/intents'
import { TextLink } from '@/components/ui/text-link'
import type { UpdateAvailable, UpdateRun, UpdateState } from '@/lib/api/types'
import { daemonKey } from '@/lib/query'
import { openRun, useCheckForUpdates, useInstallUpdate, useUpdateState } from '../api/use-update-notice'
import { CopyCommand } from './update-notice'

const BACK_WITHIN_MS = 2 * 60_000 // a restart takes seconds: past this, say so
const RETRY_AFTER_MS = 60_000 // the hub takes a new attempt a minute after a failed one

/** What an open run is doing, in a few words. */
export function runWords(run: UpdateRun): string {
  switch (run.state) {
    case 'fetching':
      return `Downloading ${run.version}…`
    case 'installing':
      return `Installing ${run.version}…`
    case 'verifying':
      return `Checking ${run.version}…`
    case 'restarting':
      return `Restarting on ${run.version}…`
    case 'done':
      return `Updated to ${run.version}`
    case 'failed':
      return `The update to ${run.version} failed`
  }
}

function Commands({ available }: { available: UpdateAvailable }) {
  return (
    <div className={`${ink.body} ${look.panel} flex flex-col gap-1.5 p-3`}>
      <p className={ink.meta}>{available.can_install ? 'Or, on the machine:' : "On the hub's machine:"}</p>
      {available.commands.map((c) => (
        <CopyCommand key={c} command={c} />
      ))}
      <p className={ink.meta}>
        Then restart <code className={ink.code}>muxtower serve</code>.
      </p>
    </div>
  )
}

/** Under the run's step: that sessions go on; once the hub has been restarting (or not answering) for two
 *  minutes, that it is not back yet. Keyed by whether it waits, so a new wait starts its own two minutes. */
function WaitNote({ waiting }: { waiting: boolean }) {
  const [late, setLate] = useState(false)
  useEffect(() => {
    if (!waiting) return
    const timer = window.setTimeout(() => setLate(true), BACK_WITHIN_MS)
    return () => window.clearTimeout(timer)
  }, [waiting])
  return (
    <p className={ink.meta}>
      {late ? 'Not back yet: check the machine.' : 'Sessions keep running; the app reconnects once the hub is back.'}
    </p>
  )
}

/** The run while it goes: its step, live; through the restart (the hub does not answer for a few seconds) it
 *  keeps asking, and says so when the hub is not back after two minutes. */
function Progress({ run, down }: { run: UpdateRun; down: boolean }) {
  const waiting = run.state === 'restarting' || down
  return (
    <div className="flex flex-col gap-1" role="status" aria-live="polite" aria-label="Hub update">
      <p className={`${ink.body} flex items-center gap-2`}>
        <Spinner tone="accent" />
        {runWords(run)}
      </p>
      <WaitNote key={waiting ? 'waiting' : 'working'} waiting={waiting} />
    </div>
  )
}

/** When the hub looked, in this device's zone: "14:05" today, else "Dec 3, 14:05". */
export function checkedAt(iso: string, now: number): string {
  const when = new Date(iso)
  const time = when.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  if (when.toDateString() === new Date(now).toDateString()) return time
  return `${when.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })}, ${time}`
}

/** What the hub's last look on PyPI found, and "Check for updates": "Up to date (checked 14:05)" when it answered
 *  and nothing is newer; that PyPI could not be reached when the last look failed. The button asks the hub now
 *  (at most once a minute there: a press inside it gives the last answer). */
function CheckLine({ daemonId, state }: { daemonId: string; state: UpdateState }) {
  const check = useCheckForUpdates(daemonId)
  const asked = state.asked_at ?? null
  const answered = state.answered_at ?? null
  const failed = asked !== null && (answered === null || Date.parse(asked) > Date.parse(answered))
  const line = check.isPending
    ? null
    : failed
      ? `Could not reach PyPI (tried ${checkedAt(asked, Date.now())})`
      : !state.available && answered !== null
        ? `Up to date (checked ${checkedAt(answered, Date.now())})`
        : null
  return (
    <div className="flex flex-wrap items-center gap-2">
      {line ? (
        <p className={failed ? ink.warning : ink.meta} role="status">
          {line}
        </p>
      ) : null}
      {check.isPending ? (
        <p className={`${ink.meta} flex items-center gap-1.5`} role="status">
          <Spinner tone="accent" /> Checking…
        </p>
      ) : null}
      <Button variant="secondary" size="sm" disabled={check.isPending} onClick={() => check.mutate()}>
        <RefreshCw /> Check for updates
      </Button>
      {check.isError ? (
        <p className={ink.noteDanger}>The hub could not check: {check.error instanceof Error ? check.error.message : 'no answer'}</p>
      ) : null}
    </div>
  )
}

/** The hub's machine page: "Update to X" as soon as a newer muxtower exists (the quiet line on Settings ›
 *  Machines keeps its week; `docs/design.md` › Newer releases), with a confirmation, the run's progress through
 *  the restart and how it ended. Where the hub cannot install it itself, why, and the commands. Under it, when it
 *  last looked and "Check for updates"; opened with a look over an hour old, it looks now (`useUpdateState`). */
export function HubUpdate({ daemonId }: { daemonId: string }) {
  const state = useUpdateState(daemonId)
  const install = useInstallUpdate(daemonId)
  const queryClient = useQueryClient()
  const [confirm, setConfirm] = useState(false)
  const run = state.data?.run ?? null
  const available = state.data?.available ?? null
  const important = state.data?.notice?.important ?? null
  const finished = useRef<string | null>(null)
  useEffect(() => {
    // Done: everything this daemon said may be older than what it runs now (its version, the app's banner).
    if (run?.state === 'done' && finished.current !== run.id) {
      finished.current = run.id
      void queryClient.invalidateQueries({ queryKey: daemonKey(daemonId) })
    }
  }, [run, daemonId, queryClient])
  const [now, setNow] = useState(() => Date.now())
  const failedAt = run?.state === 'failed' && run.finished_at ? Date.parse(run.finished_at) : null
  useEffect(() => {
    if (failedAt === null || now - failedAt >= RETRY_AFTER_MS) return
    const timer = window.setTimeout(() => setNow(Date.now()), failedAt + RETRY_AFTER_MS - now)
    return () => window.clearTimeout(timer)
  }, [failedAt, now])
  if (run && openRun(run)) return <Progress run={run} down={state.isError} />
  const retryWait = failedAt !== null && now - failedAt < RETRY_AFTER_MS
  return (
    <div className="flex flex-col gap-2 empty:hidden">
      {run?.state === 'done' ? (
        <p className={ink.success} role="status">
          {runWords(run)}
        </p>
      ) : null}
      {run?.state === 'failed' ? (
        <Banner tone="error">
          {runWords(run)}
          {run.rolled_back ? '; your version was kept' : ''}: {run.error ?? 'no reason given'}
        </Banner>
      ) : null}
      {available ? (
        <>
          <p className={important ? ink.warning : ink.body}>
            {important ? `Important (${important.reason}): ` : null}muxtower {available.latest} is available ·{' '}
            <TextLink href={available.changes_url} target="_blank" rel="noreferrer noopener">
              What changed
            </TextLink>
          </p>
          {available.can_install ? (
            <Button
              variant="primary"
              size="sm"
              className="self-start"
              disabled={retryWait}
              title={retryWait ? 'Try again in a minute' : undefined}
              onClick={() => setConfirm(true)}
            >
              <ArrowUpCircle /> {run?.state === 'failed' ? 'Try again' : `Update to ${available.latest}`}
            </Button>
          ) : (
            <p className={ink.noteWarning}>{available.cannot_install}</p>
          )}
          {!available.can_install || run?.state === 'failed' ? <Commands available={available} /> : null}
        </>
      ) : null}
      {state.data?.enabled ? <CheckLine daemonId={daemonId} state={state.data} /> : null}
      {confirm && available ? (
        <ConfirmDialog
          weight="normal"
          title={`Update the hub to ${available.latest}?`}
          description="The hub installs it and starts again on it. Sessions keep running; the app reconnects in a few seconds. Joined computers follow as their [hub] update says."
          action={
            <>
              <ArrowUpCircle /> Update
            </>
          }
          progress={install}
          onCancel={() => setConfirm(false)}
          onConfirm={() => install.mutate(available.latest, { onSuccess: () => setConfirm(false) })}
        />
      ) : null}
    </div>
  )
}
