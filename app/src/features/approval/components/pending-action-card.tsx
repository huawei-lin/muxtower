import { Check, Send, X } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Clamp } from '@/components/ui/clamp'
import { DIALOG_KIND, dialogReason } from '@/lib/agent-state'
import type { PendingAction } from '@/lib/api/types'
import { clockAt, timeLeft } from '@/lib/time'
import { useNow } from '@/lib/use-now'
import { useAnswer, useApprove, useDeny } from '../api/use-approval'
import { QuestionForm } from './question-form'

import { ink, look } from '@/components/ui/intents'

/** What the agent is waiting for and Deny (Esc). A question the agent's hook told (AskUserQuestion) is
 *  answered from what it asked: its options' text, descriptions and mockups are never read off the screen,
 *  which draws them side by side with other things. Anything else is one button per choice on screen. */
/** `agent`: its runtime's label (`runtimeLabel`), which names whose dialog it is. */
export function PendingActionCard({
  daemonId,
  sessionId,
  pending,
  agent,
}: {
  daemonId: string
  sessionId: string
  pending: PendingAction
  agent?: string
}) {
  const approve = useApprove(daemonId, sessionId, pending.request_id)
  const answer = useAnswer(daemonId, sessionId, pending.request_id)
  const deny = useDeny(daemonId, sessionId, pending.request_id)
  const busy = approve.isPending || answer.isPending || deny.isPending
  const error = approve.error ?? answer.error ?? deny.error
  const options = pending.options ?? []
  if (pending.kind === 'peer_message')
    return <PeerMessage pending={pending} busy={busy} error={error} pick={(key) => approve.mutate(key)} />
  const dialog = pending.kind === DIALOG_KIND

  return (
    <div className="flex flex-col gap-3">
      {dialog ? (
        <div className="flex flex-col gap-1">
          <p className={ink.eyebrow}>{dialogReason(agent)}</p>
          {pending.detail ? <p className={ink.body}>{pending.detail}</p> : null}
        </div>
      ) : pending.tool_name || pending.detail ? (
        <div className="flex flex-col gap-1">
          {pending.tool_name ? <p className={ink.eyebrow}>{pending.tool_name}</p> : null}
          {pending.detail ? (
            <pre className={`${look.panel} ${ink.codeBody} max-h-40 overflow-auto px-3 py-2 whitespace-pre-wrap`}>{pending.detail}</pre>
          ) : null}
        </div>
      ) : null}
      <ResetsLine at={pending.resets_at} />
      {pending.note ? <p className={ink.hint}>{pending.note}</p> : null}
      {pending.takes_text ? (
        <p className={ink.hint}>
          {pending.login ? 'Type the code in the message box and send' : 'Type your answer in the message box and send'}
        </p>
      ) : pending.questions?.length ? (
        <QuestionForm questions={pending.questions!} busy={busy} onSubmit={(answers) => answer.mutate(answers)} />
      ) : options.length ? (
        <div className="flex flex-col gap-2">
          {options.map((option) => (
            <Button
              key={option.key}
              variant={option.key === pending.recommended ? 'approve' : 'outline'}
              className="h-auto min-h-10 justify-start py-2 text-left whitespace-normal"
              disabled={busy}
              onClick={() => approve.mutate(option.key)}
            >
              {option.key === pending.recommended ? <Check /> : null}
              {option.label}
            </Button>
          ))}
        </div>
      ) : pending.note ? null : (
        <p className={ink.hint}>
          {dialog ? 'Answer it on the screen, with the keys there.' : 'Waiting for the choices to appear on screen…'}
        </p>
      )}
      <Button variant="ghost" className="self-start" disabled={busy} onClick={() => deny.mutate()}>
        <X /> {dialog ? 'Esc' : 'Deny (Esc)'}
      </Button>
      {error ? <Banner tone="error">{error.message}</Banner> : null}
    </div>
  )
}

/** When a usage limit the agent shows lifts (`resets_at`): "Resets in 2h 00m · tomorrow 22:11". Nothing while
 *  it is not said (an older daemon never says it) or has passed. */
function ResetsLine({ at }: { at?: string | null }) {
  const now = useNow()
  const until = at ? Date.parse(at) : NaN
  if (!(until > now)) return null
  return (
    <p className={ink.hint}>
      Resets in {timeLeft(until, now, true)} · {clockAt(until, now)}
    </p>
  )
}

/** A message from another agent session that Claude Code holds for the owner: who sent it, what it says,
 *  and its own two choices, Deliver and Deny. Neither is a default: nothing delivers it by accident. */
function PeerMessage({
  pending,
  busy,
  error,
  pick,
}: {
  pending: PendingAction
  busy: boolean
  error: Error | null
  pick: (key: string) => void
}) {
  const options = pending.options ?? []
  const deliver = options.find((o) => /^Deliver\b/i.test(o.label))
  const deny = options.find((o) => /^Deny\b/i.test(o.label))
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <p className={ink.eyebrow}>Message from {pending.sender ?? 'another session'}</p>
        {pending.detail ? (
          <div className={`${look.panel} ${ink.body} px-3 py-2 whitespace-pre-wrap`}>
            <Clamp>{pending.detail}</Clamp>
          </div>
        ) : null}
      </div>
      {deliver && deny ? (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" disabled={busy} onClick={() => pick(deliver.key)}>
            <Send /> Deliver
          </Button>
          <Button variant="outline" disabled={busy} onClick={() => pick(deny.key)}>
            <X /> Deny
          </Button>
        </div>
      ) : (
        <p className={ink.hint}>Waiting for the choices to appear on screen…</p>
      )}
      {error ? <Banner tone="error">{error.message}</Banner> : null}
    </div>
  )
}
