// Live's send works from wherever focus is: ⌘↵ (Ctrl+Enter here: not a Mac) and the spoken "send" reach the
// message box of the session in front with the focus on the page, a list row, the terminal or in the box;
// another field keeps its own Enter, and an open dialog or menu takes the key.
import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Drawer } from '@/components/ui/drawer'
import { draftBox } from '@/features/terminal/draft-box'
import { InputBar } from '@/features/terminal/components/input-bar'
import { useDrafts } from '@/features/terminal/store'
import { setLiveOps, setLiveTarget, stopLive, useLive } from '../live/engine'
import { LivePipeline } from '../live/pipeline'
import { LiveButton } from './live'

const mutate = vi.fn((_body: unknown, options?: { onSuccess?: () => void }) => options?.onSuccess?.())
vi.mock('@/features/terminal/api/use-terminal', () => ({
  useSendInput: () => ({ mutate, isPending: false, isError: false }),
  useAcceptSuggestion: () => ({ mutate: vi.fn(), isPending: false, reset: vi.fn(), isError: false, error: null }),
}))

const A = { daemonId: 'nas', sessionId: 's1' }
const sent = () => mutate.mock.calls.map(([body]) => (body as { text: string }).text)
const flush = () => act(async () => await new Promise((r) => setTimeout(r, 0)))

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  mutate.mockClear()
  useDrafts.setState({ drafts: {}, quotes: {}, filled: {} })
  setLiveOps(draftBox)
  setLiveTarget(A)
})
afterEach(() => {
  setLiveTarget(null)
  void stopLive()
  useLive.setState({ phase: 'off', speaking: false, pending: 0, quietSince: 0, error: null, commands: { state: 'off' }, heard: null })
  vi.unstubAllGlobals()
})

/** The session page as Live sees it: the list beside it (or in its drawer), the terminal, the message box,
 *  and another field (a search). */
function page({
  drawer = false,
  drawerOpen = false,
  overlay,
}: { drawer?: boolean; drawerOpen?: boolean; overlay?: 'dialog' | 'menu' } = {}) {
  render(
    <>
      <Drawer drawer={drawer} open={drawerOpen} onOpenChange={() => {}} label="Sessions">
        <button type="button">Plan the launch</button>
      </Drawer>
      <input aria-label="Search sessions" />
      <div tabIndex={0} data-own-keys aria-label="Terminal" />
      <InputBar daemonId="nas" sessionId="s1" />
      <LiveButton />
      {overlay === 'dialog' ? <div role="dialog" data-state="open" aria-label="Rename" /> : null}
      {overlay === 'menu' ? <div role="menu" aria-label="Session" /> : null}
    </>,
  )
  act(() => useDrafts.getState().setDraft('nas/s1', 'fix the login test'))
  act(() => useLive.setState({ phase: 'listening', speaking: false, pending: 0, quietSince: 0 }))
}

/** ⌘↵ pressed where the focus is (on the page itself when nothing has it). */
async function press() {
  const at = document.activeElement ?? document.body
  const event = new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', ctrlKey: true, bubbles: true, cancelable: true })
  act(() => void at.dispatchEvent(event))
  await flush()
  return event
}

describe("Live's ⌘↵", () => {
  it('sends the draft with the focus on the page, a list row or the terminal', async () => {
    page()
    ;(document.activeElement as HTMLElement | null)?.blur()
    await press()
    expect(sent()).toEqual(['fix the login test'])

    act(() => useDrafts.getState().setDraft('nas/s1', 'then run the checks'))
    screen.getByRole('button', { name: 'Plan the launch' }).focus()
    await press()
    act(() => useDrafts.getState().setDraft('nas/s1', 'and push'))
    screen.getByLabelText('Terminal').focus()
    await press()
    expect(sent()).toEqual(['fix the login test', 'then run the checks', 'and push'])
  })

  it('sends with a closed drawer still mounted (a narrow window, the list or session layout)', async () => {
    page({ drawer: true })
    expect(document.querySelector('[role="dialog"][inert]')).not.toBeNull() // the closed drawer
    await press()
    expect(sent()).toEqual(['fix the login test'])
  })

  it('sends from a row of the session list in its open drawer', async () => {
    page({ drawer: true, drawerOpen: true })
    screen.getByRole('button', { name: 'Plan the launch' }).focus()
    await press()
    expect(sent()).toEqual(['fix the login test'])
  })

  it('sends from the message box itself, once', async () => {
    page()
    screen.getByRole('textbox', { name: 'Message the agent' }).focus()
    await press()
    expect(sent()).toEqual(['fix the login test'])
  })

  it('leaves another field its own Enter', async () => {
    page()
    screen.getByRole('textbox', { name: 'Search sessions' }).focus()
    const event = await press()
    expect(event.defaultPrevented).toBe(false)
    expect(sent()).toEqual([])
  })

  it.each(['dialog', 'menu'] as const)('does nothing while a %s is open', async (overlay) => {
    page({ overlay })
    const event = await press()
    expect(event.defaultPrevented).toBe(false)
    expect(sent()).toEqual([])
  })
})

describe("Live's spoken commands", () => {
  it('"send" sends the draft with the message box unfocused; pause and resume act the same', async () => {
    page()
    screen.getByRole('button', { name: 'Plan the launch' }).focus()
    // Live's pipeline on the real message box, each short segment a command the device's spotter is sure of.
    let heard = ''
    const live = new LivePipeline({ transcribe: vi.fn(), ops: () => draftBox, cue: () => {}, spot: async () => heard as never })
    const say = (command: string) => {
      heard = command
      return act(() => live.segment({ target: A, audio: new Blob(['500']), ms: 500, pcm: new Float32Array(1) }))
    }
    await say('send')
    expect(sent()).toEqual(['fix the login test'])
    expect(screen.getByRole('textbox', { name: 'Message the agent' })).not.toHaveFocus()
    await say('pause')
    expect(live.state).toBe('paused')
    await say('resume')
    expect(live.state).toBe('listening')
  })
})
