import { expect, it } from 'vitest'
import type { PendingAction } from '@/lib/api/types'
import { keepsComposer, promptTitle } from './docked-prompt'

const base: PendingAction = { state: 'needs_permission', tool_name: null, detail: null, recommended: null, questions: [], options: [] }
const q = (header: string | null) => ({ question: 'Which?', header, multi_select: false, free_text: false, options: [{ label: 'A' }] })

it('says what a prompt asks in a few words, for its line', () => {
  expect(promptTitle({ ...base, tool_name: 'Bash' })).toBe('Allow Bash?')
  expect(promptTitle(base)).toBe('A choice to make')
  expect(promptTitle({ ...base, questions: [q('Retry policy')] })).toBe('Retry policy')
  expect(promptTitle({ ...base, questions: [q(null)] })).toBe('A question')
  expect(promptTitle({ ...base, questions: [q('A'), q('B'), q('C')] })).toBe('3 questions')
  expect(promptTitle({ ...base, kind: 'peer_message', sender: 'builder-7' })).toBe('Message from builder-7')
  expect(promptTitle({ ...base, kind: 'dialog' }, 'Codex')).toBe('Waiting on a Codex dialog')
  expect(promptTitle({ ...base, takes_text: true, login: true })).toBe('A code to type')
})

it('says why a turn failed, and leaves the message box to go on with', () => {
  const failed = (kind: string) => ({ ...base, state: 'error', error: { kind, since: '2026-01-05T12:00:00Z' } }) as PendingAction
  expect(promptTitle(failed('login_required'))).toBe('Signed out')
  expect(promptTitle(failed('usage_limit'))).toBe('Usage limit reached')
  expect(promptTitle(failed('from a newer daemon'))).toBe('Its last turn failed')
  expect(promptTitle({ ...base, state: 'error' })).toBe('Its last turn failed') // an older daemon
  expect(keepsComposer(failed('connection'))).toBe(true)
  expect(keepsComposer(base)).toBe(false)
})
