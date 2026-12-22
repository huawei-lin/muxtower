/** One session: what it is asking (with its choices) first, then Anthropic's turn summary and the last
 *  reply, paged. Choosing takes two taps: the first picks an option, the second confirms it. */
import { BODY_LINES, TEXT_WIDTH } from '@/display/limits'
import type { Screen } from '@/display/screen'
import { columns, fit, pad, width, wrap } from '@/display/text'
import type { PendingAction, PendingQuestion, Session } from '@/hub/types'
import type { Action } from '@/input/gestures'
import { back, findSession, placeKey, type AppState, type Draft, type Nav, type Outcome } from '@/state/model'
import { linkLabel } from './chrome'
import { age, failedLine, plain, stateLabel } from './format'
import { answer, draftFor, oneTap, questionLayout, questionsOf, type Choice } from './questions'

const READING = 'read'
const PROMPT_LINES = 4
const STEP = BODY_LINES - 1 // a page keeps one line of the previous one
const MARK = width('> ')
const NAME_PX = 380
const FULL_REPLY = '── full reply ──'
/** After the option the hub picks when none is given (`pending.recommended`). */
const SUGGESTED = '  (suggested)'

interface Layout {
  lines: string[]
  choices: Choice[]
  /** The questions being answered one at a time, when the prompt has them. */
  questions: PendingQuestion[]
}

/** Options are only offered while the session is actually waiting on them. */
const pendingOf = (s: Session) => (s.needs_attention && s.pending?.options?.length ? s.pending : null)

/** What it asks: the tool and what it would run, then its options, the suggested one marked. */
function promptLayout(pending: PendingAction, session: Session) {
  const lines: string[] = []
  const choices: Choice[] = []
  const tool = pending.tool_name && session.state !== 'needs_answer' ? `${pending.tool_name.toUpperCase()}  ` : ''
  const prompt = wrap(`${tool}${pending.detail ?? ''}`, TEXT_WIDTH)
  lines.push(...prompt.slice(0, PROMPT_LINES))
  if (prompt.length > PROMPT_LINES) lines[PROMPT_LINES - 1] = fit(`${lines[PROMPT_LINES - 1]} …`, TEXT_WIDTH)
  for (const option of pending.options ?? []) {
    const suggested = option.key === pending.recommended && (pending.options?.length ?? 0) > 1
    const room = TEXT_WIDTH - MARK - (suggested ? width(SUGGESTED) : 0)
    choices.push({ key: option.key, label: option.label, line: lines.length })
    lines.push(fit(option.label, room) + (suggested ? SUGGESTED : ''))
  }
  return { lines, choices }
}

export function layout(session: Session, draft: Draft | null = null): Layout {
  const lines: string[] = []
  let choices: Choice[] = []
  const questions = questionsOf(session)
  const pending = pendingOf(session)
  if (questions.length) {
    const asking = questionLayout(questions, draftFor(session, draft), 0)
    lines.push(...asking.lines, '')
    choices = asking.choices
  } else if (pending) {
    const asking = promptLayout(pending, session)
    lines.push(...asking.lines, '')
    choices = asking.choices
  }
  if (session.state === 'error') lines.push(...wrap(failedLine(session.pending), TEXT_WIDTH), '')
  // A trigger its agent made, waiting for approval: said with its instruction, never approved here (in the app).
  for (const ask of session.trigger_approvals ?? []) {
    lines.push(...wrap(`Trigger approval: ${ask.name}`, TEXT_WIDTH))
    if (ask.instruction) lines.push(...wrap(plain(ask.instruction), TEXT_WIDTH))
    lines.push(...wrap('Approve or reject it in the app.', TEXT_WIDTH), '')
  }
  if (session.pending?.takes_text)
    lines.push(...wrap(session.pending.login ? 'Enter the login code in the app.' : 'Type your answer in the app.', TEXT_WIDTH), '')
  if (session.held_inputs?.some((input) => input.delivery === 'owner'))
    lines.push(...wrap('A held message is waiting for you in the app.', TEXT_WIDTH), '')
  if (session.login_input_notice_id) lines.push(...wrap('A message held during a login was not sent', TEXT_WIDTH), '')
  if (session.held_not_sent)
    lines.push(...wrap(`${session.held_not_sent} held message${session.held_not_sent === 1 ? ' was' : 's were'} not sent`, TEXT_WIDTH), '')
  // Its last turn ended with no reply to the owner's message (an error, or nothing at all): Retry is in the app.
  if (session.unanswered && session.state !== 'error')
    lines.push(...wrap('No reply: the agent ended the turn without answering. Retry in the app.', TEXT_WIDTH), '')
  // Under the question, what led to it. Summary first: what the agent needs (its platform's turn summary),
  // then the hub's short version of the reply (or the platform's one-liner); the full reply follows for
  // whoever pages on.
  const turn = session.summary
  const short = session.reply_summary ?? turn?.recent ?? turn?.detail
  const said = [turn?.needs && `Needs: ${turn.needs}`, short].filter(Boolean)
  for (const text of said) lines.push(...wrap(String(text), TEXT_WIDTH))
  const reply = plain(session.last_message ?? '')
  if (said.length && reply) lines.push('', session.reply_summary ? FULL_REPLY : '')
  lines.push(...wrap(reply, TEXT_WIDTH))
  if (!lines.some((l) => l.trim())) lines.push('Nothing to show yet.')
  return { lines, choices, questions }
}

const keyOf = (id: string) => placeKey({ screen: 'session', id })

/** The chosen option, or READING; with choices on offer and nothing remembered, the first choice. */
function cursorOf(nav: Nav, id: string, choices: Choice[]): string {
  const saved = nav.cursors[keyOf(id)]
  if (saved === READING && choices.length) return READING
  return choices.find((c) => c.key === saved)?.key ?? choices[0]?.key ?? READING
}

export function sessionView(state: AppState, id: string, now: number): Screen {
  const session = findSession(state, id)
  if (!session) return { header: 'Session ended', body: ['This session is gone.'], footer: '2× back' }
  const { lines, choices } = layout(session, state.nav.draft)
  const cursor = cursorOf(state.nav, id, choices)
  const chosen = choices.find((c) => c.key === cursor)
  // While choosing, the page holds the cursor; while reading, it starts at the reading position.
  const offset = chosen ? Math.max(0, chosen.line - BODY_LINES + 1) : Math.min(state.nav.offset, Math.max(0, lines.length - BODY_LINES))
  const marked = lines.map((line, i) => {
    const choice = choices.find((c) => c.line === i)
    return choice ? pad(choice.key === cursor ? '>' : '', MARK) + line : line
  })
  const body = marked.slice(offset, offset + BODY_LINES)
  const pages = Math.max(1, Math.ceil(Math.max(0, lines.length - BODY_LINES) / STEP) + 1)
  const page = Math.min(pages, Math.ceil(offset / STEP) + 1)
  const armed = choices.find((c) => c.key === state.nav.armed)
  const footer = armed
    ? `tap again: ${armed.label}`
    : (state.notice ?? (chosen ? 'tap choose · 2× back' : `${pages > 1 ? `${page}/${pages} · ` : ''}tap: talk · 2× back`))
  const status = linkLabel(state) ?? `${stateLabel(session.state)} ${age(session.updated_at, now)}`
  return { header: columns([session.name, status], [NAME_PX], TEXT_WIDTH), body, footer }
}

export function sessionAct(state: AppState, id: string, action: Action): Outcome {
  const { nav } = state
  const session = findSession(state, id)
  if (action === 'back' || !session) return { nav: action === 'back' ? back(nav) : nav, notice: null }
  const { lines, choices, questions } = layout(session, nav.draft)
  const cursor = cursorOf(nav, id, choices)
  const at = choices.findIndex((c) => c.key === cursor)
  const set = (patch: Partial<Nav>, to = cursor): Outcome => ({
    nav: { ...nav, cursors: { ...nav.cursors, [keyOf(id)]: to }, armed: null, ...patch },
    notice: null,
  })
  const lastOffset = Math.max(0, lines.length - BODY_LINES)

  switch (action) {
    case 'down':
      if (at >= 0 && at < choices.length - 1) return set({}, choices[at + 1].key)
      if (at === choices.length - 1 && at >= 0) return set({ offset: Math.min(STEP, lastOffset) }, READING)
      return set({ offset: Math.min(lastOffset, nav.offset + STEP) })
    case 'up':
      if (at > 0) return set({}, choices[at - 1].key)
      if (at === 0) return set({})
      if (nav.offset > 0) return set({ offset: Math.max(0, nav.offset - STEP) })
      return choices.length ? set({ offset: 0 }, choices[choices.length - 1].key) : set({})
    case 'select': {
      if (at < 0) return { nav, listen: 'start' } // reading: a tap answers by voice
      if (questions.length) return answerAct(nav, session, questions, cursor)
      if (nav.armed === cursor)
        return {
          nav: { ...nav, armed: null },
          notice: 'Sending…',
          command: { type: 'approve', id, option: cursor },
        }
      return { nav: { ...nav, cursors: { ...nav.cursors, [keyOf(id)]: cursor }, armed: cursor }, notice: null }
    }
    default:
      return { nav }
  }
}

/** A tap on a question's choice: tick it, arm it, or (armed) answer and go on to the next question. */
function answerAct(nav: Nav, session: Session, questions: PendingQuestion[], cursor: string): Outcome {
  const draft = draftFor(session, nav.draft)
  const cursors = (to: string) => ({ ...nav.cursors, [keyOf(session.id)]: to })
  if (!oneTap(questions, draft, cursor) && nav.armed !== cursor)
    return { nav: { ...nav, cursors: cursors(cursor), armed: cursor, draft }, notice: null }
  const answered = answer(questions, draft, cursor)
  if (answered.send)
    return {
      nav: { ...nav, armed: null, draft: null },
      notice: 'Sending…',
      command: { type: 'answer', id: session.id, answers: answered.send },
    }
  const next = answered.draft.picked.length > draft.picked.length
  const first = questionLayout(questions, answered.draft, 0).choices[0]?.key ?? READING
  return { nav: { ...nav, cursors: cursors(next ? first : cursor), armed: null, draft: answered.draft, offset: 0 }, notice: null }
}
