import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { PendingQuestion } from '@/lib/api/types'
import { QuestionForm, needsForm } from './question-form'
import { promptArmed } from '@/test/prompt-armed'

const fruit: PendingQuestion = {
  question: 'Which fruits?', header: 'Fruit', multi_select: true,
  options: [{ label: 'Apple' }, { label: 'Banana' }, { label: 'Cherry', description: 'Dark red' }],
} // prettier-ignore
const size: PendingQuestion = { question: 'Which size?', multi_select: false, options: [{ label: 'Small' }, { label: 'Large' }] }

it('takes a form for several questions or several answers, not for a single choice', () => {
  expect(needsForm([fruit, size])).toBe(true)
  expect(needsForm([fruit])).toBe(true)
  expect(needsForm([size])).toBe(false)
  expect(needsForm(undefined)).toBe(false)
})

// One single-choice question with mockups (made-up content), as the agent's hook gives it.
const highlight: PendingQuestion = {
  question: 'How should the open session stand out?', header: 'Highlight', multi_select: false,
  options: [
    { label: 'Accent bar + tint (Recommended)', description: 'A bar and a tint', preview: '┌────────────┐\n│ ▍● planner │\n│ ○ 天气 19h  │\n└────────────┘' },
    { label: 'Solid accent row', description: 'The whole row in the accent' },
    { label: 'Outline card', preview: '╭────╮\n│ 圆角 │\n╰────╯' },
  ],
} // prettier-ignore

it('answers a single choice with one tap, by the label the agent gave', () => {
  const submit = vi.fn()
  render(<QuestionForm questions={[highlight]} busy={false} onSubmit={submit} />)
  expect(screen.queryByRole('button', { name: /Submit answers/ })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: /Outline card/ }))
  expect(submit).toHaveBeenCalledWith([['Outline card']])
})

it('shows the mockup of the option pointed at, else the first, and none glued onto the labels', () => {
  render(<QuestionForm questions={[highlight]} busy={false} onSubmit={() => {}} />)
  const labels = screen.getAllByRole('button').map((b) => b.textContent)
  // Each numbered, as in the agent's terminal.
  expect(labels).toEqual([
    '1Accent bar + tint (Recommended)A bar and a tint',
    '2Solid accent rowThe whole row in the accent',
    '3Outline card',
  ])
  expect(screen.getByLabelText('Preview').textContent).toContain('○ 天气 19h')
  fireEvent.mouseEnter(screen.getByRole('button', { name: /Outline card/ }))
  expect(screen.getByLabelText('Preview').textContent).toBe('╭────╮\n│ 圆角 │\n╰────╯')
  fireEvent.mouseEnter(screen.getByRole('button', { name: /Solid accent row/ }))
  expect(screen.queryByLabelText('Preview')).toBeNull()
  expect(screen.getByText('No preview for this option')).toBeTruthy()
})

it('asks several questions a tab each, then submits them all from a last tab that reviews them', () => {
  const submit = vi.fn()
  render(<QuestionForm questions={[fruit, size]} busy={false} onSubmit={submit} />)
  expect(screen.getByRole('radio', { name: /Fruit/ }).getAttribute('aria-checked')).toBe('true')
  fireEvent.click(screen.getByRole('checkbox', { name: /Apple/ }))
  fireEvent.click(screen.getByRole('checkbox', { name: /Cherry/ }))
  fireEvent.click(screen.getByRole('checkbox', { name: /Apple/ })) // and back out
  fireEvent.click(screen.getByRole('checkbox', { name: /Banana/ }))
  fireEvent.click(screen.getByRole('radio', { name: 'Submit' })) // straight to the review: the size not answered yet
  expect(screen.getByText('Not answered yet')).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Submit answers' })).toBeDisabled()
  fireEvent.click(screen.getByRole('radio', { name: /Question 2/ }))
  fireEvent.click(screen.getByRole('radio', { name: /Small/ }))
  fireEvent.click(screen.getByRole('radio', { name: 'Submit' })) // a single choice goes on: here it was the last one anyway
  fireEvent.click(screen.getByRole('radio', { name: /Question 2/ }))
  fireEvent.click(screen.getByRole('radio', { name: /Large/ })) // changed: one answer only
  expect(screen.getByText('Cherry, Banana')).toBeTruthy() // on the review it went on to
  fireEvent.click(screen.getByRole('button', { name: 'Submit answers' }))
  expect(submit).toHaveBeenCalledWith([['Cherry', 'Banana'], ['Large']])
})

it('one question taking several answers: pick any, then Submit, no tabs', () => {
  const submit = vi.fn()
  render(<QuestionForm questions={[fruit]} busy={false} onSubmit={submit} />)
  expect(screen.queryByRole('radiogroup', { name: 'Questions' })).toBeNull()
  fireEvent.click(screen.getByRole('checkbox', { name: /Banana/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Submit answers' }))
  expect(submit).toHaveBeenCalledWith([['Banana']])
})

describe('by number (the prompt in front)', () => {
  afterEach(() => vi.restoreAllMocks())

  it('not as it appears: a key pressed in its first moments was meant for what was there before', () => {
    const submit = vi.fn()
    render(<QuestionForm questions={[highlight]} busy={false} onSubmit={submit} byNumber />)
    fireEvent.keyDown(document.body, { key: '1' })
    expect(submit).not.toHaveBeenCalled()
    promptArmed()
    fireEvent.keyDown(document.body, { key: '1' })
    expect(submit).toHaveBeenCalledWith([['Accent bar + tint (Recommended)']])
  })

  it('a digit picks the option it numbers; a single choice is answered by it', () => {
    const submit = vi.fn()
    render(<QuestionForm questions={[highlight]} busy={false} onSubmit={submit} byNumber />)
    expect(screen.getByRole('button', { name: /Outline card/ }).getAttribute('aria-keyshortcuts')).toBe('3')
    promptArmed()
    fireEvent.keyDown(document.body, { key: '7' }) // no seventh option
    expect(submit).not.toHaveBeenCalled()
    fireEvent.keyDown(document.body, { key: '3' })
    expect(submit).toHaveBeenCalledWith([['Outline card']])
  })

  it('in a form: a digit picks in the tab shown, a single choice goes on, and the arrows step between tabs', () => {
    const submit = vi.fn()
    render(<QuestionForm questions={[fruit, size]} busy={false} onSubmit={submit} byNumber />)
    promptArmed()
    fireEvent.keyDown(document.body, { key: '2' }) // Banana
    fireEvent.keyDown(document.body, { key: 'ArrowRight' })
    fireEvent.keyDown(document.body, { key: '2' }) // Large, and on to the review
    expect(screen.getByRole('button', { name: 'Submit answers' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: 'Submit answers' }))
    expect(submit).toHaveBeenCalledWith([['Banana'], ['Large']])
  })

  it('never while typing, nor without byNumber', () => {
    const submit = vi.fn()
    const { unmount } = render(
      <>
        <input aria-label="elsewhere" />
        <QuestionForm questions={[highlight]} busy={false} onSubmit={submit} byNumber />
      </>,
    )
    promptArmed()
    fireEvent.keyDown(screen.getByLabelText('elsewhere'), { key: '1' })
    unmount()
    render(<QuestionForm questions={[highlight]} busy={false} onSubmit={submit} />)
    fireEvent.keyDown(document.body, { key: '1' })
    expect(submit).not.toHaveBeenCalled()
  })
})
