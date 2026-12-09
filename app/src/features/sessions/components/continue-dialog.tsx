import { useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { Spinner } from '@/components/ui/indicators'
import { ink } from '@/components/ui/intents'
import type { Continuation, Session } from '@/lib/api/types'
import { useContinueCheck, useContinueInTerminal } from '../api/use-continue'
import { deviceOf } from '../model/facets'
import { SessionLaunchError } from './session-launch-error'

/** What a run is doing, said while it runs. */
export const PROGRESS: Partial<Record<Continuation['step'], string>> = {
  closing: 'Closing it in the Claude app…',
  starting: 'Starting it here…',
}

/** The button that runs it, by how the last run ended: a pane that did not start is started again. While the
 *  Claude app has it open (and it has not been closed yet), it archives it anyway and waits for the app. */
const runLabel = (last: Continuation | undefined, appOpen: boolean) =>
  last?.step === 'failed' && last.retry
    ? 'Retry'
    : appOpen
      ? 'Archive and wait'
      : last?.step === 'failed'
        ? 'Try again'
        : 'Continue in terminal'

/** Continue in terminal, said first: it closes in the Claude app (archived on the account), then goes on in a
 *  terminal on its machine with its whole conversation, typed into as the owner. Why it cannot is said here
 *  (its transcript is looked for as it opens), then how far it got, and how it ended; once it runs in its
 *  pane, that session opens. */
export function ContinueDialog({ daemonId, session, onClose }: { daemonId: string; session: Session; onClose: () => void }) {
  const navigate = useNavigate()
  const run = useContinueInTerminal(daemonId, session.id)
  const check = useContinueCheck(daemonId, session.id, run.isPending)
  const where = deviceOf(session) ?? 'its machine'
  const now = check.data
  const last = run.data ?? (now?.step === 'failed' ? now : undefined)
  const blocked = now?.step === 'blocked' ? now.reason : null
  const notice = run.data?.login_notice ?? now?.login_notice
  const appOpen = now?.step === 'ready' ? (now.app_open ?? null) : null
  const finished = run.data?.step === 'done' ? run.data.session_id : null
  const progress = run.isPending ? (PROGRESS[now?.step ?? 'closing'] ?? PROGRESS.closing) : null

  const openSession = (sessionId: string) => {
    onClose()
    void navigate({ to: '/d/$daemonId/s/$sessionId', params: { daemonId, sessionId }, search: true })
  }

  const start = () =>
    run.mutate(Boolean(appOpen), {
      onSuccess: (result) => {
        if (result.step === 'done' && result.session_id && !result.login_notice) openSession(result.session_id)
      },
    })

  return (
    <Dialog open onOpenChange={(isOpen) => !isOpen && !run.isPending && onClose()}>
      <DialogContent title="Continue in terminal">
        <div className="flex flex-col gap-3">
          <p className={ink.body}>
            {session.name} closes in the Claude app and goes on in a terminal on {where}, its whole conversation kept. You can still follow
            it from the Claude apps (claude.ai, your phone): the terminal is on Remote Control. muxtower types into it as you, so nothing
            waits for Deliver.
          </p>
          {check.isLoading ? <p className={ink.hint}>Looking for its conversation on {where}…</p> : null}
          {notice ? <p className={ink.body}>{notice}</p> : null}
          {check.error ? <Banner tone="error">{check.error.message}</Banner> : null}
          {blocked ? <Banner tone="warning">{blocked}</Banner> : null}
          {appOpen && !blocked ? <Banner tone="warning">{appOpen}</Banner> : null}
          {progress ? (
            <p role="status" className="flex items-center gap-1.5">
              <Spinner />
              <span className={ink.body}>{progress}</span>
            </p>
          ) : null}
          {!run.isPending && last?.step === 'failed' ? (
            <SessionLaunchError conflict={last.conflict} message={last.reason} daemonId={daemonId} node={session.node} />
          ) : null}
          {!run.isPending && run.error ? <SessionLaunchError error={run.error} daemonId={daemonId} node={session.node} /> : null}
          {finished ? (
            <Button onClick={() => openSession(finished)}>Open session</Button>
          ) : (
            <Button onClick={start} disabled={run.isPending || check.isLoading || check.isError || Boolean(blocked)}>
              {runLabel(last, Boolean(appOpen))}
            </Button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

/** Continue in terminal as a link by the message box's note of a Claude-app session (`composerNote`): it
 *  opens the dialog. Nothing where the daemon does not offer it. */
export function ContinueLink({ daemonId, session }: { daemonId: string; session: Session }) {
  const [open, setOpen] = useState(false)
  if (!session.capabilities.continue_terminal) return null
  return (
    <>
      <Button variant="link" size={null} onClick={() => setOpen(true)} title={session.continue_blocked ?? undefined}>
        Continue in terminal
      </Button>
      {open ? <ContinueDialog daemonId={daemonId} session={session} onClose={() => setOpen(false)} /> : null}
    </>
  )
}
