import { setSuggestionTaker } from '@/lib/suggestion-key'
import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useLive } from '../live/engine'
import { LiveBar, LiveButton, LiveChip, sendKey } from './live'

/** What the chip says to a screen reader: its state in full, then the words to say (or what was heard). */
const status = () => document.querySelector('[data-component="live chip"] [role="status"]')!.textContent

beforeEach(() => vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} })))
afterEach(() => localStorage.clear())
afterEach(() => useLive.setState({ phase: 'off', speaking: false, pending: 0, error: null, commands: { state: 'off' }, heard: null }))

it('writing: its title follows the moment; the commands to say after it', () => {
  useLive.setState({ phase: 'listening', commands: { state: 'ready' } })
  const { rerender } = render(
    <>
      <LiveChip />
      <LiveButton />
    </>,
  )
  const hint = '· say send or Ctrl+↵ to send, pause to stop writing · commands on device'
  expect(status()).toBe(`Live · speak to write${hint}`)
  act(() => useLive.setState({ speaking: true }))
  rerender(
    <>
      <LiveChip />
      <LiveButton />
    </>,
  )
  expect(status()).toBe(`Live · hearing you…${hint}`)
  act(() => useLive.setState({ speaking: false, pending: 1 }))
  expect(status()).toBe(`Live · writing…${hint}`)
  act(() => useLive.setState({ pending: 2 }))
  expect(status()).toBe(`Live · writing… (2)${hint}`)
  expect(screen.getByRole('button', { name: 'Live: writing. Turn Live off' })).toHaveTextContent('Live') // the chip: short
  expect(screen.queryByRole('button', { name: 'Turn Live on' })).toBeNull() // the toggle leaves while it is on
  expect(screen.getByRole('button', { name: 'Live: writing. Turn Live off' }).title).toContain('say send or Ctrl+↵ to send') // its tooltip
})

it('commands only (paused): another look, how to write again, and a tap', () => {
  useLive.setState({ phase: 'paused', commands: { state: 'ready' } })
  render(
    <>
      <LiveChip />
      <LiveButton />
    </>,
  )
  expect(status()).toContain('Commands only· say resume to write again')
  expect(screen.getByRole('button', { name: /Write again/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Live: commands only. Turn Live off' })).toBeInTheDocument()
  expect(screen.queryByText('Live · writing what you say')).toBeNull()
})

it('paused without the spotter: nothing can be heard, only a tap resumes', () => {
  useLive.setState({ phase: 'paused', commands: { state: 'off' } })
  render(<LiveChip />)
  expect(status()).toContain('Paused· tap to resume')
  expect(screen.getByRole('button', { name: /Resume/ })).toBeInTheDocument()
})

it("what was heard takes the hint's place in the same row, then the hint comes back", () => {
  vi.useFakeTimers()
  useLive.setState({
    phase: 'listening',
    commands: { state: 'ready' },
    heard: { event: { kind: 'command', command: 'send', done: true, how: 'on device' }, at: Date.now() },
  })
  render(<LiveChip />)
  expect(status()).toBe('Live · speak to write✓ sent')
  expect(screen.getByRole('button', { name: 'Live: writing. Turn Live off' })).toHaveTextContent('✓ sent') // in the chip, for a moment
  act(() => void vi.advanceTimersByTime(2100))
  expect(status()).toContain('say send or Ctrl+↵ to send')
  vi.useRealTimers()
})

it('Read aloud: a toggle in the chip beside pause; on, Play and Read all over the box whenever there is a reply', async () => {
  const { useSpeech } = await import('../live/speech')
  useSpeech.setState({ readAloud: false, speaking: false, last: null, unheard: {} })
  useLive.setState({ phase: 'listening', commands: { state: 'ready' } })
  const both = (reply: string | null) => (
    <>
      <LiveBar daemonId="d" sessionId="s" reply={reply} />
      <LiveChip />
    </>
  )
  const { rerender } = render(both(null))
  expect(screen.queryByRole('group', { name: 'Read aloud' })).toBeNull()
  const toggle = screen.getByRole('button', { name: /Read aloud: say each turn/ })
  act(() => toggle.click())
  expect(useSpeech.getState().readAloud).toBe(true)
  expect(screen.getByRole('button', { name: /Read aloud: on/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Stop writing/ })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /^Play/ })).toBeDisabled() // no reply yet
  rerender(both('Done.'))
  expect(screen.getByRole('button', { name: /^Play/ })).toBeEnabled() // a reply: Play can always say it
  expect(screen.getByRole('button', { name: /Read all/ })).toBeEnabled()
  expect(screen.getByRole('button', { name: /^Stop$/ })).toBeDisabled() // only while speaking
  expect(screen.queryByText('new')).toBeNull()
  act(() => useSpeech.setState({ unheard: { 'd/s': true }, speaking: true }))
  expect(screen.getByRole('button', { name: /^Play/ })).toHaveTextContent('new') // came while away
  expect(screen.getByRole('button', { name: /^Stop$/ })).toBeEnabled()
  act(() => useSpeech.setState({ readAloud: false, last: null, speaking: false, unheard: {} }))
})

it('⌘↵ pressed while still speaking: the bar says it sends once that is written', () => {
  useLive.setState({ phase: 'listening', speaking: true, then: 'send', commands: { state: 'ready' } })
  render(<LiveChip />)
  expect(status()).toContain('Live · hearing you… then sending')
  expect(screen.getByRole('button', { name: 'Live: writing. Turn Live off' })).toHaveTextContent('Live · sending…')
})

it('the words to say: once, in a tip over the box, until Got it', () => {
  useLive.setState({ phase: 'listening', commands: { state: 'ready' } })
  const { unmount } = render(<LiveBar />)
  expect(screen.getByText(/Live: say send or press Ctrl\+↵ to send, pause to stop writing/)).toBeInTheDocument()
  act(() => screen.getByRole('button', { name: 'Got it' }).click())
  expect(screen.queryByText(/Live: say send/)).toBeNull()
  unmount()
  render(<LiveBar />)
  expect(screen.queryByText(/Live: say send/)).toBeNull() // never again on this device
})

it("⌘↵ with Live on: takes the agent's suggestion only while Live is idle; busy with speech, it sends that", () => {
  const take = vi.fn(() => true)
  setSuggestionTaker(take)
  const press = () => sendKey(new KeyboardEvent('keydown', { code: 'Enter', ctrlKey: true }))
  useLive.setState({ phase: 'listening', speaking: false, pending: 0, quietSince: 0 })
  expect(press()).toBe(true) // idle, box empty, a suggestion showing: taken
  expect(take).toHaveBeenCalledTimes(1)
  useLive.setState({ speaking: true }) // hearing you: armed instead
  press()
  useLive.setState({ speaking: false, pending: 1 }) // writing: armed instead
  press()
  useLive.setState({ pending: 0, quietSince: Date.now() }) // it just paused: a next word may follow
  press()
  expect(take).toHaveBeenCalledTimes(1)
  setSuggestionTaker(null)
})
