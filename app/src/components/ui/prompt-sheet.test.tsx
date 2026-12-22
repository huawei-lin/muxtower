import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { AnsweredDot, NeedsYouLine, OptionNumber, PromptSheet, PromptSheetBody } from './prompt-sheet'

it("draws a docked prompt in its state's tone: a question's violet, anything else a permission's amber", () => {
  const { rerender } = render(
    <PromptSheet state="needs_answer" aria-label="Needs you">
      <NeedsYouLine state="needs_answer" icon={<svg />} trail={<span>Reply</span>}>
        3 questions
      </NeedsYouLine>
      <PromptSheetBody>body</PromptSheetBody>
    </PromptSheet>,
  )
  const sheet = screen.getByLabelText('Needs you')
  expect(sheet.className).toContain('before:bg-state-question')
  expect(screen.getByText('Needs you').className).toContain('text-state-question')
  expect(screen.getByText('3 questions').className).toContain('truncate') // cut, never wrapped
  expect(screen.getByText('Reply')).toBeInTheDocument()
  rerender(<PromptSheet state="needs_trust" aria-label="Needs you" />)
  expect(screen.getByLabelText('Needs you').className).toContain('before:bg-state-permission')
})

it('numbers an option: picked in the accent, on a filled button in its text colour', () => {
  render(
    <>
      <OptionNumber n={1} />
      <OptionNumber n={2} on />
      <OptionNumber n={3} filled />
      <AnsweredDot on />
    </>,
  )
  expect(screen.getByText('1').className).toContain('border-border')
  expect(screen.getByText('2').className).toContain('bg-accent')
  expect(screen.getByText('3').className).toContain('border-current')
})
