import { ArrowLeft, ArrowRight, Check, Square, SquareCheck } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { AnsweredDot, OptionNumber } from '@/components/ui/prompt-sheet'
import { Segmented } from '@/components/ui/segmented'
import type { PendingQuestion } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { useControlSize } from '@/lib/use-control-size'
import { ink, look } from '@/components/ui/intents'
import { usePickByNumber } from '../hooks/use-pick-by-number'
import { OwnAnswer, ownAnswer } from './own-answer'

/** Whether a prompt's questions need a form: more than one, or one taking several answers. A single
 *  choice is one tap on its option instead. */
export const needsForm = (questions: PendingQuestion[] | undefined) =>
  !!questions && (questions.length > 1 || questions.some((q) => q.multi_select))

const SUBMIT_TAB = 'submit'

/**
 * All of a multiple-choice prompt's questions, from what the agent asked (its hook), never from the screen.
 * Each option is numbered: a tap or its digit picks it (`byNumber`: the digits 1–9 work from the page, as in
 * the agent's terminal). A single choice (one question, one answer) is answered by that pick. One question
 * taking several answers: pick any, then Submit. Several questions: a tab each (a dot once answered), then a
 * last tab that reviews the answers and submits them, as the agent's own form does; a single choice there
 * goes on to the next tab, and ← → step between tabs. Options with a mockup (`preview`) show the one pointed
 * at or focused (else the picked one, else the first) beside the list where there is room, under it on a
 * phone, as the agent's terminal does. Where the daemon can give one (`free_text`), the last option is an answer
 * of the owner's own (`OwnAnswer`): instead of a single choice's option, or beside a multi-select's. Its text is kept
 * while the form shows: over tabs, a session update, an answer that failed. `leave`: the button that leaves them all
 * unanswered, in the row of Next or Submit; a single choice has neither, so it is the row under its options.
 */
export function QuestionForm({
  questions,
  busy,
  onSubmit,
  leave,
  byNumber = false,
}: {
  questions: PendingQuestion[]
  busy: boolean
  onSubmit: (answers: string[][], typed?: (string | null)[]) => void
  leave?: ReactNode
  byNumber?: boolean
}) {
  const size = useControlSize()
  const [picked, setPicked] = useState<string[][]>(() => questions.map(() => []))
  const [drafts, setDrafts] = useState<string[]>(() => questions.map(() => ''))
  const [writing, setWriting] = useState<boolean[]>(() => questions.map(() => false))
  const [tab, setTab] = useState('0')
  const single = !needsForm(questions)
  const tabbed = questions.length > 1
  const index = tab === SUBMIT_TAB ? questions.length : Number(tab)
  const go = (to: number) => setTab(to >= questions.length ? SUBMIT_TAB : String(Math.max(0, to)))
  const set = <T,>(all: T[], at: number, value: T) => all.map((v, i) => (i === at ? value : v))
  // What the owner wrote, where their own answer is the one picked; null: none, or nothing that can be sent.
  const own = questions.map((q, i) => (q.free_text && writing[i] ? ownAnswer(drafts[i]!) : null))
  const answered = (i: number) => (writing[i] ? own[i] !== null : picked[i]!.length > 0)
  const complete = questions.every((_, i) => answered(i))
  const submit = (labels: string[][]) => (own.some((text) => text !== null) ? onSubmit(labels, own) : onSubmit(labels))

  /** Opens the field of the owner's own answer: instead of a single choice's pick; a multi-select's again closes it. */
  const write = (at: number) => {
    const multi = questions[at]!.multi_select ?? false
    setWriting((all) => set(all, at, multi ? !all[at] : true))
    if (!multi) setPicked((all) => set(all, at, []))
  }

  const pick = (at: number, label: string) => {
    if (single) return onSubmit([[label]])
    const multi = questions[at]!.multi_select ?? false
    if (!multi) setWriting((all) => set(all, at, false))
    setPicked((all) =>
      all.map((labels, i) =>
        i !== at ? labels : multi ? (labels.includes(label) ? labels.filter((l) => l !== label) : [...labels, label]) : [label],
      ),
    )
    if (tabbed && !multi) go(at + 1)
  }
  const current = index < questions.length ? questions[index] : undefined
  usePickByNumber(
    current ? current.options.length + (current.free_text ? 1 : 0) : 0,
    (n) => {
      if (!current || busy) return
      const option = current.options[n]
      if (option) pick(index, option.label)
      else write(index)
    },
    byNumber,
    tabbed ? (by) => go(index + by) : undefined,
  )

  return (
    <div className="flex flex-col gap-3">
      {tabbed ? (
        <Segmented
          aria-label="Questions"
          size={size}
          value={tab}
          onChange={setTab}
          options={[
            ...questions.map((q, i) => ({
              value: String(i),
              label: (
                <>
                  <AnsweredDot on={answered(i)} />
                  {q.header || `Question ${i + 1}`}
                </>
              ),
            })),
            { value: SUBMIT_TAB, label: <><Check className="size-4" aria-hidden />Submit</> }, // prettier-ignore
          ]}
        />
      ) : null}
      {current ? (
        <Question
          key={index}
          question={current}
          picked={picked[index]!}
          single={single}
          leave={single ? leave : undefined}
          busy={busy}
          onPick={(label) => pick(index, label)}
          own={
            current.free_text ? (
              <OwnAnswer
                n={current.options.length + 1}
                role={single ? undefined : current.multi_select ? 'checkbox' : 'radio'}
                open={writing[index]!}
                onOpen={() => write(index)}
                value={drafts[index]!}
                onChange={(text) => setDrafts((all) => set(all, index, text))}
                busy={busy}
                size={size}
                onEnter={single ? () => submit([[]]) : tabbed ? () => go(index + 1) : undefined}
                sends={single}
              />
            ) : null
          }
          size={size}
        />
      ) : (
        <dl className="flex flex-col gap-2">
          {questions.map((q, i) => (
            <div key={`${i}-${q.question}`} className="flex flex-col gap-0.5">
              <dt className={ink.meta}>{q.header || q.question}</dt>
              <dd className={cn('break-words', answered(i) ? ink.body : ink.noteWarning)}>
                {answered(i) ? [...picked[i]!, ...(own[i] ? [own[i]] : [])].join(', ') : 'Not answered yet'}
              </dd>
            </div>
          ))}
        </dl>
      )}
      {tabbed && current ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="ghost" size={size} disabled={index === 0} onClick={() => go(index - 1)}>
            <ArrowLeft /> Back
          </Button>
          <Button variant="outline" size={size} onClick={() => go(index + 1)}>
            Next <ArrowRight />
          </Button>
          {leave}
          <span className={cn(ink.meta, 'ml-auto')}>
            {index + 1} of {questions.length}
          </span>
        </div>
      ) : null}
      {!single && (!tabbed || !current) ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="approve" size={size} disabled={busy || !complete} onClick={() => submit(picked)}>
            <Check /> Submit answers
          </Button>
          {leave}
        </div>
      ) : null}
    </div>
  )
}

function Question({
  question: q,
  picked,
  single,
  leave,
  busy,
  onPick,
  own,
  size,
}: {
  question: PendingQuestion
  picked: string[]
  single: boolean
  leave?: ReactNode
  busy: boolean
  onPick: (label: string) => void
  own: ReactNode
  size: 'sm' | 'md'
}) {
  const [pointed, setPointed] = useState<number | null>(null)
  const previews = q.options.some((o) => o.preview)
  const chosen = q.options.findIndex((o) => picked.includes(o.label))
  const shown = q.options[pointed ?? (chosen >= 0 ? chosen : 0)]?.preview
  return (
    <fieldset className="flex min-w-0 flex-col gap-2">
      <legend className="mb-1 flex flex-col gap-0.5">
        <span className={ink.strong}>{q.question}</span>
        {q.multi_select ? <span className={ink.meta}>Pick any</span> : null}
      </legend>
      <div className={cn('flex flex-col gap-3', previews && '@container')}>
        <div className={cn('grid gap-3', previews && '@xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]')}>
          <div className="flex min-w-0 flex-col gap-2" onMouseLeave={() => setPointed(null)}>
            {q.options.map((option, n) => {
              const on = picked.includes(option.label)
              const Box = on ? SquareCheck : Square
              return (
                <Button
                  key={option.label}
                  variant="option"
                  size={null}
                  role={single ? undefined : q.multi_select ? 'checkbox' : 'radio'}
                  aria-checked={single ? undefined : on}
                  aria-keyshortcuts={n < 9 ? String(n + 1) : undefined}
                  disabled={busy}
                  onClick={() => onPick(option.label)}
                  onMouseEnter={() => setPointed(n)}
                  onFocus={() => setPointed(n)}
                  className={cn('items-start', size === 'md' ? 'min-h-10' : 'min-h-8')}
                >
                  <OptionNumber n={n + 1} on={on} />
                  <span className="flex min-w-0 flex-1 flex-col">
                    <span>{option.label}</span>
                    {option.description && option.description !== option.label ? (
                      <span className={ink.meta}>{option.description}</span>
                    ) : null}
                  </span>
                  {q.multi_select ? <Box className={cn('mt-0.5 size-4 shrink-0', on ? ink.accent : ink.quiet)} aria-hidden /> : null}
                </Button>
              )
            })}
            {own}
            {leave}
          </div>
          {previews ? (
            shown ? (
              <pre className={`${look.mockup} self-start px-3 py-2`} aria-label="Preview">
                {shown}
              </pre>
            ) : (
              <p className={ink.meta}>No preview for this option</p>
            )
          ) : null}
        </div>
      </div>
    </fieldset>
  )
}
