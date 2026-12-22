import { Check, RotateCw, Send, X } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Clamp } from '@/components/ui/clamp'
import { OptionNumber } from '@/components/ui/prompt-sheet'
import { cn } from '@/lib/cn'
import { useControlSize } from '@/lib/use-control-size'
import { DIALOG_KIND, dialogReason, errorWords } from '@/lib/agent-state'
import type { PendingAction } from '@/lib/api/types'
import { clockAt, timeLeft } from '@/lib/time'
import { useNow } from '@/lib/use-now'
import { useAnswer, useApprove, useDeny, useRetry } from '../api/use-approval'
import { usePickByNumber } from '../hooks/use-pick-by-number'
import { needsForm, QuestionForm } from './question-form'

import { ink, look } from '@/components/ui/intents'

/** What the agent is waiting for, and a way out of it: Cancel for a question, Deny for a permission (how the agent is
 *  told differs by agent: a key, or a refusal through its server).
 *  A question the agent's hook told (AskUserQuestion) is answered from what it asked: its options' text, descriptions
 *  and mockups are never read off the screen, which draws them side by side with other things. Anything else is one
 *  button per choice on screen.
 *  The way out is in the form's action row, or on the line that says there is nothing to pick; under a list where one
 *  tap answers, it is the last row, as wide as the options, but in another tone and without a number. */
/** `agent`: its runtime's label (`runtimeLabel`), which names whose dialog it is. `headed`: a line above it
 *  already says what is asked (`PromptSheet`'s), so it does not say it again. `byNumber`: the digits 1–9 pick
 *  its options from the page (it is the prompt in front). Each option is numbered either way. */
export function PendingActionCard({
  daemonId,
  sessionId,
  pending,
  agent,
  headed = false,
  byNumber = false,
}: {
  daemonId: string
  sessionId: string
  pending: PendingAction
  agent?: string
  headed?: boolean
  byNumber?: boolean
}) {
  const size = useControlSize()
  const approve = useApprove(daemonId, sessionId, pending.request_id)
  const answer = useAnswer(daemonId, sessionId, pending.request_id)
  const deny = useDeny(daemonId, sessionId, pending.request_id)
  const busy = approve.isPending || answer.isPending || deny.isPending
  const error = approve.error ?? answer.error ?? deny.error
  const options = pending.options ?? []
  const choosing = !pending.takes_text && !pending.questions?.length && pending.kind !== 'peer_message'
  usePickByNumber(options.length, (n) => !busy && approve.mutate(options[n]!.key), byNumber && choosing)
  if (pending.kind === 'peer_message')
    return <PeerMessage pending={pending} busy={busy} error={error} pick={(key) => approve.mutate(key)} />
  if (pending.state === 'error') return <FailedTurn daemonId={daemonId} sessionId={sessionId} pending={pending} headed={headed} />
  const dialog = pending.kind === DIALOG_KIND
  // A question read off the screen has choices only; its state says it is one.
  const asked = pending.state === 'needs_answer' || !!pending.questions?.length || !!pending.takes_text
  const [word, title] = dialog ? ['Esc', 'Sends Esc to the agent'] : asked ? ['Cancel', 'Leaves it unanswered'] : ['Deny', 'Refuses it']
  const out = { title, disabled: busy, onClick: () => deny.mutate() }
  const leave = (
    <Button variant="outline" size={size} {...out}>
      <X /> {word}
    </Button>
  )
  /** Under the options, its icon in their numbers' column; `rowSize`: theirs (a question's have none). */
  const leaveRow = (rowSize: 'sm' | 'md' | null) => (
    <Button
      variant="secondary"
      size={rowSize}
      className={cn('h-auto justify-start py-2 text-left', !rowSize && 'px-3', size === 'md' ? 'min-h-10' : 'min-h-8')}
      {...out}
    >
      <span className="flex size-5 shrink-0 items-center justify-center">
        <X />
      </span>
      {word}
    </Button>
  )

  return (
    <div className="flex flex-col gap-3">
      {dialog ? (
        <div className="flex flex-col gap-1">
          {headed ? null : <p className={ink.eyebrow}>{dialogReason(agent)}</p>}
          {pending.detail ? <p className={ink.body}>{pending.detail}</p> : null}
        </div>
      ) : (pending.tool_name && !headed) || pending.detail ? (
        <div className="flex flex-col gap-1">
          {pending.tool_name && !headed ? <p className={ink.eyebrow}>{pending.tool_name}</p> : null}
          {pending.detail ? (
            <pre className={`${look.panel} ${ink.codeBody} max-h-40 overflow-auto px-3 py-2 whitespace-pre-wrap`}>{pending.detail}</pre>
          ) : null}
        </div>
      ) : null}
      <ResetsLine at={pending.resets_at} />
      {pending.note ? <p className={ink.hint}>{pending.note}</p> : null}
      {pending.takes_text ? (
        <div className="flex items-center gap-2">
          <p className={cn(ink.hint, 'min-w-0 flex-1')}>
            {pending.login ? 'Type the code in the message box and send' : 'Type your answer in the message box and send'}
          </p>
          {leave}
        </div>
      ) : pending.questions?.length ? (
        <QuestionForm
          key={pending.request_id} // another prompt never gets this one's draft
          questions={pending.questions!}
          busy={busy}
          leave={needsForm(pending.questions) ? leave : leaveRow(null)}
          byNumber={byNumber}
          onSubmit={(answers, typed) => answer.mutate({ answers, typed })}
        />
      ) : options.length ? (
        <div className="flex flex-col gap-2">
          {options.map((option, n) => {
            const usual = option.key === pending.recommended
            return (
              <Button
                key={option.key}
                variant={usual ? 'approve' : 'outline'}
                size={size}
                className={cn('h-auto justify-start py-2 text-left whitespace-normal', size === 'md' ? 'min-h-10' : 'min-h-8')}
                disabled={busy}
                aria-keyshortcuts={n < 9 ? String(n + 1) : undefined}
                onClick={() => approve.mutate(option.key)}
              >
                <OptionNumber n={n + 1} filled={usual} />
                <span className="min-w-0 flex-1">{option.label}</span>
                {usual ? <Check aria-hidden /> : null}
              </Button>
            )
          })}
          {leaveRow(size)}
        </div>
      ) : (
        <div className="flex items-center gap-2">
          <p className={cn(ink.hint, 'min-w-0 flex-1')}>
            {dialog ? 'Answer it on the screen, with the keys there.' : 'Waiting for the choices to appear on screen…'}
          </p>
          {leave}
        </div>
      )}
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

/** Its last turn failed: why, in the agent's words, and how it goes on. Nothing to choose or deny; Try again lets the
 *  next task held for it through (a daemon that says no `error` has none to ask). */
function FailedTurn({
  daemonId,
  sessionId,
  pending,
  headed,
}: {
  daemonId: string
  sessionId: string
  pending: PendingAction
  headed: boolean
}) {
  const size = useControlSize()
  const retry = useRetry(daemonId, sessionId)
  const { title, then } = errorWords(pending)
  return (
    <div className="flex flex-col gap-3">
      {headed ? null : <p className={ink.eyebrow}>{title}</p>}
      {pending.detail ? <p className={`${ink.body} whitespace-pre-wrap`}>{pending.detail}</p> : null}
      <ResetsLine at={pending.resets_at} />
      <p className={ink.hint}>{then}</p>
      {pending.error ? (
        <Button variant="outline" size={size} className="self-start" disabled={retry.isPending} onClick={() => retry.mutate()}>
          <RotateCw /> Try again
        </Button>
      ) : null}
      {retry.data ? (
        <p role="status" className={ink.hint}>
          {!retry.data.held
            ? 'Nothing is waiting for it: send it a message to go on.'
            : 'The next one waiting goes once its message box is empty.'}
        </p>
      ) : null}
      {retry.error ? <Banner tone="error">{retry.error.message}</Banner> : null}
    </div>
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
