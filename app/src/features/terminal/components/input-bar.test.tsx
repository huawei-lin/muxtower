import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useDrafts } from '../store'
import { forgetSessionAttachments, forgetAttachments } from '@/lib/attachment-drafts'
import type { TokenSource } from '@/components/ui/token-menu'
import { InputBar } from './input-bar'
import { attachChoices } from './composer-controls'
import { draftBox } from '../draft-box'
import { fontsLoading } from '@/test/fonts'
import { promptArmed } from '@/test/prompt-armed'

const mutate = vi.fn((_body: unknown, options?: { onSuccess?: () => void; onError?: (error: Error) => void }) => options?.onSuccess?.())
const acceptSuggestion = vi.fn()
const acceptReset = vi.fn()
// What the suggestion's request did, as a test sets it: a refusal shows its banner.
const acceptState: { isError: boolean; error: Error | null } = { isError: false, error: null }
vi.mock('../api/use-terminal', () => ({
  useSendInput: () => ({ mutate, mutateAsync: mutate, isPending: false, isError: false }),
  useAcceptSuggestion: () => ({ mutate: acceptSuggestion, isPending: false, reset: acceptReset, ...acceptState }),
}))
// jsdom draws no pictures: one that fits is sent as it is anyway. `hold` keeps the next one in the works.
let hold: Promise<void> | null = null
let encoding: Promise<string> | undefined
vi.mock('../images', async (actual) => ({
  ...(await actual<typeof import('../images')>()),
  base64: async (blob: Blob, signal: AbortSignal) => encoding ?? (await actual<typeof import('../images')>()).base64(blob, signal),
  shrink: async (file: Blob) => {
    await hold
    return { blob: file, type: file.type }
  },
}))

/** A screen that is a phone's (a coarse pointer) or not. */
function device(phone: boolean) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: phone && query.includes('coarse'),
    addEventListener() {},
    removeEventListener() {},
  }))
}

beforeEach(() => {
  encoding = undefined
  mutate.mockClear()
  useDrafts.setState({ drafts: {}, quotes: {}, filled: {} })
})
afterEach(() => {
  act(() => forgetAttachments(() => true))
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const box = () => screen.getByRole('textbox', { name: 'Message the agent' })
const reply = () => screen.getByRole('textbox', { name: 'Reply to this quote' })

describe('InputBar', () => {
  it('sends the login code only to the matching dialog and keeps it out of the saved draft', () => {
    device(false)
    useDrafts.getState().setDraft('nas/s1', 'chat draft')
    const { rerender } = render(<InputBar daemonId="nas" sessionId="s1" textDialog={{ rule: 'login-code', login: true }} />)
    const code = screen.getByRole('textbox', { name: 'Login code' })
    expect(code).toHaveValue('')
    fireEvent.change(code, { target: { value: 'example-code' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(mutate.mock.calls[0]![0]).toEqual({ text: 'example-code', enter: true, dialogRule: 'login-code' })
    expect(code).toHaveValue('')
    rerender(<InputBar daemonId="nas" sessionId="s1" />)
    expect(box()).toHaveValue('chat draft')
  })

  it('takes focus with the cursor at the end when a message is filled in from outside', () => {
    device(true)
    render(<InputBar daemonId="nas" sessionId="s1" />)
    expect(box()).not.toHaveFocus()
    act(() => useDrafts.getState().fill('nas/s1', '!ls -la\npwd'))
    expect(box()).toHaveFocus()
    expect(box()).toHaveValue('!ls -la\npwd')
    expect((box() as HTMLTextAreaElement).selectionStart).toBe('!ls -la\npwd'.length)
  })

  it('keeps quotes above the box, apart from what is typed, and sends them first', () => {
    device(false)
    useDrafts.getState().addQuote('nas/s1', 'Pick a date')
    useDrafts.getState().addQuote('nas/s1', 'Or 11/4')
    render(<InputBar daemonId="nas" sessionId="s1" />)
    expect(screen.getByRole('list', { name: 'Quoted' }).textContent).toContain('Pick a date')
    expect(box()).toHaveValue('') // the box is for typing
    fireEvent.click(screen.getAllByRole('button', { name: 'Remove quote' })[1]!)
    fireEvent.change(box(), { target: { value: '11/9 works' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(mutate.mock.calls[0]![0]).toEqual({ text: '> Pick a date\n\n11/9 works', enter: true })
    expect(useDrafts.getState()).toMatchObject({ drafts: {}, quotes: {} }) // sent: both go
  })

  it('opens a quote on a tap to reply to that part alone, and sends each reply under its quote', () => {
    device(false)
    useDrafts.getState().addQuote('nas/s1', 'Pick a date')
    useDrafts.getState().addQuote('nas/s1', 'Jill has not answered')
    render(<InputBar daemonId="nas" sessionId="s1" />)
    fireEvent.click(screen.getByRole('button', { name: /Pick a date/ }))
    const reply = screen.getByRole('textbox', { name: 'Reply to this quote' })
    expect(document.activeElement).toBe(reply)
    fireEvent.change(reply, { target: { value: '11/9-11/11' } })
    fireEvent.click(screen.getByRole('button', { name: /Pick a date/ })) // closed: its reply shows under it
    expect(screen.queryByRole('textbox', { name: 'Reply to this quote' })).toBeNull()
    expect(screen.getByRole('button', { name: /Pick a date/ }).textContent).toContain('11/9-11/11')
    fireEvent.change(box(), { target: { value: 'the rest as you said' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(mutate.mock.calls[0]![0]).toEqual({
      text: '> Pick a date\n\n11/9-11/11\n\n> Jill has not answered\n\nthe rest as you said',
      enter: true,
    })
  })

  it('Reply opens the new quote and focuses its own reply; Enter there goes on to the box; Enter there sends', () => {
    device(false)
    render(<InputBar daemonId="nas" sessionId="s1" />)
    screen.getByRole('button', { name: 'Send' }).focus() // as after the click on Reply
    act(() => useDrafts.getState().addQuote('nas/s1', 'Pick a date'))
    expect(reply()).toHaveFocus()
    fireEvent.change(reply(), { target: { value: '11/9' } })
    fireEvent.keyDown(reply(), { key: 'Enter', keyCode: 229, isComposing: true }) // an input method's: nothing
    fireEvent.keyDown(reply(), { key: 'Enter', shiftKey: true }) // a new line: nothing here either
    expect(reply()).toHaveFocus()
    fireEvent.keyDown(reply(), { key: 'Enter' })
    expect(box()).toHaveFocus() // on to the message box, nothing sent
    expect(mutate).not.toHaveBeenCalled()
    fireEvent.keyDown(box(), { key: 'Enter' }) // the box empty: sends the quote and its reply, no second Enter
    expect(mutate.mock.calls[0]![0]).toEqual({ text: '> Pick a date\n\n11/9', enter: true })
  })

  it('quoting again opens and focuses the newest quote, even one already there', () => {
    device(false)
    render(<InputBar daemonId="nas" sessionId="s1" />)
    act(() => useDrafts.getState().addQuote('nas/s1', 'one'))
    act(() => useDrafts.getState().addQuote('nas/s1', 'two'))
    expect(reply()).toHaveFocus() // one reply field open: the newest's
    expect(screen.getAllByRole('textbox', { name: 'Reply to this quote' })).toHaveLength(1)
    expect(screen.getByRole('button', { expanded: true }).textContent).toContain('two')
    box().focus()
    act(() => useDrafts.getState().addQuote('nas/s1', 'one')) // already quoted: once, and opened again
    expect(useDrafts.getState().quotes['nas/s1']).toHaveLength(2)
    expect(screen.getByRole('button', { expanded: true }).textContent).toContain('one')
    expect(reply()).toHaveFocus()
  })

  it('never sends a quote alone on a first Enter: it goes on to the line to write; a second one sends', () => {
    device(false)
    render(<InputBar daemonId="nas" sessionId="s1" />)
    act(() => useDrafts.getState().addQuote('nas/s1', 'Pick a date'))
    fireEvent.keyDown(box(), { key: 'Enter', keyCode: 229, isComposing: true }) // an input method's Enter
    fireEvent.keyDown(box(), { key: 'Enter' })
    expect(mutate).not.toHaveBeenCalled()
    expect(box()).toHaveFocus()
    expect(box()).toHaveAttribute('placeholder', 'Add a message, or Enter again to send')
    fireEvent.keyDown(box(), { key: 'Enter', shiftKey: true }) // a new line, as ever: nothing sent
    expect(mutate).not.toHaveBeenCalled()
    fireEvent.keyDown(box(), { key: 'Enter' })
    expect(mutate.mock.calls[0]![0]).toEqual({ text: '> Pick a date', enter: true })
  })

  it('sends a quote with something written on the first Enter', () => {
    device(false)
    render(<InputBar daemonId="nas" sessionId="s1" />)
    act(() => useDrafts.getState().addQuote('nas/s1', 'Pick a date'))
    fireEvent.change(box(), { target: { value: '11/9' } })
    fireEvent.keyDown(box(), { key: 'Enter' })
    expect(mutate.mock.calls[0]![0]).toEqual({ text: '> Pick a date\n\n11/9', enter: true })
  })

  it('starts over when more is quoted after a first Enter', () => {
    device(false)
    render(<InputBar daemonId="nas" sessionId="s1" />)
    act(() => useDrafts.getState().addQuote('nas/s1', 'one'))
    fireEvent.keyDown(box(), { key: 'Enter' })
    act(() => useDrafts.getState().addQuote('nas/s1', 'two'))
    fireEvent.keyDown(box(), { key: 'Enter' })
    expect(mutate).not.toHaveBeenCalled()
  })

  it('sends on Enter with a keyboard, but not on the Enter that picks an input method word', () => {
    device(false)
    render(<InputBar daemonId="nas" sessionId="s1" />)
    fireEvent.change(box(), { target: { value: 'ceshi' } })
    fireEvent.keyDown(box(), { key: 'Enter', keyCode: 229 })
    expect(mutate).not.toHaveBeenCalled()
    fireEvent.keyDown(box(), { key: 'Enter' })
    expect(mutate).toHaveBeenCalledTimes(1)
  })

  it('on a phone, return is a new line, Send sends, and quoting focuses the quote', () => {
    device(true)
    render(<InputBar daemonId="nas" sessionId="s1" />)
    fireEvent.change(box(), { target: { value: 'first part' } })
    fireEvent.keyDown(box(), { key: 'Enter' })
    expect(mutate).not.toHaveBeenCalled()
    act(() => useDrafts.getState().addQuote('nas/s1', 'quote it'))
    expect(reply()).toHaveFocus() // ready to reply to it (its keyboard may stay down)
    fireEvent.keyDown(reply(), { key: 'Enter' })
    expect(reply()).toHaveFocus() // return in it: a new line, as in the box
    fireEvent.keyDown(box(), { key: 'Enter' })
    expect(mutate).not.toHaveBeenCalled() // return on a phone never sends
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(mutate).toHaveBeenCalledTimes(1)
  })

  it('with a conversation, empties the box at once; one not sent stays there, said why, and is not put back', () => {
    device(false)
    const tracked = { sent: vi.fn(), failed: vi.fn() }
    const track = vi.fn(() => tracked)
    let fail: ((error: Error) => void) | undefined
    mutate.mockImplementationOnce((_body, options) => {
      fail = options?.onError
    })
    useDrafts.getState().addQuote('nas/s1', 'Pick a date')
    render(<InputBar daemonId="nas" sessionId="s1" track={track} />)
    fireEvent.change(box(), { target: { value: 'Friday' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(track).toHaveBeenCalledWith('> Pick a date\n\nFriday')
    expect(useDrafts.getState()).toMatchObject({ drafts: {}, quotes: {} }) // shown in the conversation instead
    fireEvent.change(box(), { target: { value: 'and Saturday' } })
    act(() => fail!(new TypeError('Failed to fetch')))
    expect(tracked.failed).toHaveBeenCalledWith(new TypeError('Failed to fetch')) // said in the conversation, with Retry
    expect(box()).toHaveValue('and Saturday') // what was typed since stays; the failed one is not put back
    expect(useDrafts.getState().quotes['nas/s1']).toBeUndefined()
  })

  it('says one quiet line about where messages wait, when given', () => {
    device(false)
    render(
      <InputBar
        daemonId="nas"
        sessionId="s1"
        note="This session is open in the Claude app on build-box: messages wait for Deliver there"
      />,
    )
    expect(screen.getByText(/messages wait for Deliver there/)).toBeInTheDocument()
    expect(screen.queryByRole('status')).toBeNull() // a hint, not a banner
  })

  it('holds everything in one box: the note, the words and the toolbar with its chips, nothing beside it', () => {
    device(false)
    render(
      <InputBar
        daemonId="nas"
        sessionId="s1"
        note="Messages wait for Deliver there"
        noteAction={<button>Continue in terminal</button>}
        chips={<button>Send now · interrupts</button>}
        extra={<button>Speak</button>}
      />,
    )
    const composer = document.querySelector('[data-component="composer"]')!
    for (const name of ['Show keys and files', 'Send now · interrupts', 'Speak', 'Send', 'Continue in terminal'])
      expect(composer.contains(screen.getByRole('button', { name }))).toBe(true)
    expect(composer.contains(box())).toBe(true)
    // A chip shows: two rows, the words on top (first in order), the toolbar's sides under them.
    expect(composer.getAttribute('data-rows')).toBe('two')
  })

  it('sizes every control and the one-row text by the pointer: 40 px for a finger, 34 px with a mouse', () => {
    for (const [phone, size] of [
      [true, '10'],
      [false, '[2.125rem]'],
    ] as const) {
      device(phone)
      const { unmount } = render(<InputBar daemonId="nas" sessionId="s1" images />)
      const controls = [...document.querySelectorAll<HTMLElement>('[data-component="composer"] [data-toolbar-control]')]
      expect(controls.map((c) => c.getAttribute('aria-label'))).toEqual([expect.stringMatching(/^Show keys/), 'Add photos', 'Send'])
      for (const c of controls) expect(c.className.split(' '), c.getAttribute('aria-label')!).toContain(`size-${size}`)
      expect(box().className.split(' ')).toContain(`min-h-${size}`) // one row: the text's row is the controls'
      unmount()
    }
  })

  it('is one row while the words take a line and no chip shows; two once they need more, back to one when cleared', async () => {
    device(false)
    render(<InputBar daemonId="nas" sessionId="s1" />)
    const composer = document.querySelector('[data-component="composer"]')!
    expect(composer.getAttribute('data-rows')).toBe('one') // empty, focused or not
    act(() => box().focus())
    expect(composer.getAttribute('data-rows')).toBe('one')
    const field = box()
    fireEvent.change(field, { target: { value: 'first line\nsecond line' } })
    expect(composer.getAttribute('data-rows')).toBe('two')
    expect(box()).toBe(field) // the same element: focus and caret untouched
    expect(field).toHaveFocus()
    fireEvent.change(field, { target: { value: '' } })
    expect(composer.getAttribute('data-rows')).toBe('two') // emptied (a send): not in the frame the message lands
    await act(() => new Promise((done) => requestAnimationFrame(() => done(undefined))))
    expect(composer.getAttribute('data-rows')).toBe('one')
  })

  it('a late web font that wraps the words onto a second line makes it two rows (no resize of the box)', () => {
    device(false)
    let lines = 1 // the fallback: the words on one line
    vi.spyOn(HTMLTextAreaElement.prototype, 'scrollHeight', 'get').mockImplementation(() => lines * 20)
    const fonts = fontsLoading('loaded')
    try {
      render(<InputBar daemonId="nas" sessionId="s1" />)
      const composer = document.querySelector('[data-component="composer"]')!
      const field = box()
      field.style.lineHeight = '20px' // jsdom lays nothing out: one line is 20 px
      fireEvent.change(field, { target: { value: 'words that take one line in the fallback' } })
      expect(composer.getAttribute('data-rows')).toBe('one')
      lines = 2 // the web font in, wider: they wrap
      fonts.loaded()
      expect(composer.getAttribute('data-rows')).toBe('two')
    } finally {
      fonts.restore()
      vi.restoreAllMocks()
    }
  })

  it('takes pasted pictures where the session does, shows them over the words and sends them along', async () => {
    device(false)
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => undefined }))
    render(<InputBar daemonId="nas" sessionId="s1" images />)
    const shot = new File([new Uint8Array([137, 80, 78, 71])], 'shot.png', { type: 'image/png' })
    await act(async () => {
      fireEvent.paste(box(), { clipboardData: { files: [shot] } })
    })
    await vi.waitFor(() => expect(screen.getByRole('list', { name: 'Pictures' }).querySelectorAll('img')).toHaveLength(1))
    fireEvent.change(box(), { target: { value: 'what broke?' } })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    })
    await vi.waitFor(() => expect(mutate).toHaveBeenCalled())
    expect(mutate.mock.calls[0]![0]).toEqual({
      text: 'what broke?', enter: true, images: [{ media_type: 'image/png', data: 'iVBORw==' }],
    }) // prettier-ignore
    expect(screen.queryByRole('list', { name: 'Pictures' })).toBeNull()
  })

  it('tracks image-only sends in the outbox so the picture stays visible while queued', async () => {
    device(false)
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => undefined }))
    const sent = vi.fn()
    const failed = vi.fn()
    const track = vi.fn(() => ({ sent, failed }))
    render(<InputBar daemonId="nas" sessionId="s1" images track={track} />)
    const shot = new File([new Uint8Array([137, 80, 78, 71])], 'shot.png', { type: 'image/png' })
    await act(async () => {
      fireEvent.paste(box(), { clipboardData: { files: [shot] } })
    })
    await vi.waitFor(() => expect(screen.getByRole('list', { name: 'Pictures' }).querySelectorAll('img')).toHaveLength(1))
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    })
    await vi.waitFor(() => expect(sent).toHaveBeenCalled())
    expect(track).toHaveBeenCalledWith(
      '',
      expect.objectContaining({
        images: [expect.objectContaining({ type: 'image/png' })],
      }),
    )
    expect(failed).not.toHaveBeenCalled()
  })

  it('keeps pasted pictures alongside draft text when switching to another session and coming back', async () => {
    device(false)
    vi.stubGlobal(
      'URL',
      class extends URL {
        static createObjectURL = vi.fn(() => 'blob:kept')
        static revokeObjectURL = vi.fn()
      },
    )
    const { rerender, unmount } = render(<InputBar daemonId="nas" sessionId="s1" images />)
    const shot = new File([new Uint8Array([137, 80, 78, 71])], 'shot.png', { type: 'image/png' })
    await act(async () => {
      fireEvent.paste(box(), { clipboardData: { files: [shot] } })
    })
    await vi.waitFor(() => expect(screen.getByRole('list', { name: 'Pictures' }).querySelectorAll('img')).toHaveLength(1))
    fireEvent.change(box(), { target: { value: 'check this screenshot' } })

    rerender(<InputBar daemonId="nas" sessionId="s1" images textDialog={{ rule: 'login', login: true }} />)
    expect(screen.queryByRole('list', { name: 'Pictures' })).toBeNull()

    // Switching to another session shows an empty box without s1's picture.
    rerender(<InputBar daemonId="nas" sessionId="s2" images />)
    expect(box()).toHaveValue('')
    expect(screen.queryByRole('list', { name: 'Pictures' })).toBeNull()

    // Unmounting and remounting s1 (as navigating back does) keeps both draft text and picture.
    unmount()
    render(<InputBar daemonId="nas" sessionId="s1" images />)
    expect(box()).toHaveValue('check this screenshot')
    expect(screen.getByRole('list', { name: 'Pictures' }).querySelectorAll('img')).toHaveLength(1)
  })

  it('discarding the draft while encoding prevents the old picture from being sent', async () => {
    device(false)
    vi.stubGlobal(
      'URL',
      class extends URL {
        static createObjectURL = vi.fn(() => 'blob:pending')
        static revokeObjectURL = vi.fn()
      },
    )
    let finish!: (value: string) => void
    encoding = new Promise((resolve) => {
      finish = resolve
    })
    render(<InputBar daemonId="hub" sessionId="s1" images />)
    const shot = new File(['shot'], 'shot.png', { type: 'image/png' })
    fireEvent.paste(box(), { clipboardData: { files: [shot] } })
    await screen.findByRole('img', { name: 'Picture 1' })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:pending')
    act(() => forgetSessionAttachments('hub', 's1'))
    await act(async () => finish('c2hvdA=='))
    expect(mutate).not.toHaveBeenCalled()
  })

  it('photos are one tap in the toolbar at any width; camera (touch) and file are in the + panel', () => {
    const wide = (touch: boolean) =>
      vi.stubGlobal('matchMedia', (query: string) => ({
        // a wide screen: never a phone's width; the pointer a finger or a mouse
        matches: query.includes('coarse') ? touch : query.includes('max-width') ? false : true,
        addEventListener() {},
        removeEventListener() {},
      }))
    wide(true) // an unfolded foldable, a tablet
    const touch = render(<InputBar daemonId="nas" sessionId="s1" images />)
    const photos = screen.getByRole('button', { name: 'Add photos' })
    const library = document.querySelector<HTMLInputElement>('input[data-picker="photos"]')!
    expect(library.accept).toBe('image/*,video/*')
    expect(library.multiple).toBe(true)
    expect(library.hasAttribute('capture')).toBe(false) // the library, not the camera
    const opened = vi.spyOn(library, 'click')
    fireEvent.click(photos)
    expect(opened).toHaveBeenCalledTimes(1) // no menu: the picker itself
    expect(screen.queryByRole('button', { name: 'Add pictures or files' })).toBeNull() // no paperclip swap
    fireEvent.click(screen.getByRole('button', { name: 'Show keys, camera and files' }))
    expect(screen.getByRole('button', { name: 'Camera' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'File' })).toBeTruthy()
    expect(document.querySelector<HTMLInputElement>('input[data-picker="camera"]')!.getAttribute('capture')).toBe('environment')
    expect(screen.getByRole('button', { name: 'Escape' })).toBeTruthy() // the key pad as it was
    touch.unmount()
    wide(false) // a mouse: photos still one tap, the panel has File only
    const mouse = render(<InputBar daemonId="nas" sessionId="s1" images />)
    expect(screen.getByRole('button', { name: 'Add photos' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Show keys and files' }))
    expect(screen.queryByRole('button', { name: 'Camera' })).toBeNull()
    expect(screen.getByRole('button', { name: 'File' })).toBeTruthy()
    mouse.unmount()
    render(<InputBar daemonId="nas" sessionId="s1" />) // a session that takes no pictures: files only
    expect(screen.queryByRole('button', { name: 'Add photos' })).toBeNull()
  })

  it('shows a placeholder at once while a pasted picture is made small, and Send waits for it', async () => {
    device(false)
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => undefined }))
    let done = () => {}
    hold = new Promise<void>((resolve) => (done = resolve))
    render(<InputBar daemonId="nas" sessionId="s1" images />)
    fireEvent.change(box(), { target: { value: 'look' } })
    const photo = new File([new Uint8Array([255, 216, 255])], 'big.jpg', { type: 'image/jpeg' })
    await act(async () => {
      fireEvent.paste(box(), { clipboardData: { files: [photo] } })
    })
    expect(screen.getByRole('listitem', { name: 'Adding a picture' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    await act(async () => {
      done()
      hold = null
      await new Promise((r) => setTimeout(r, 50))
    })
    expect(screen.queryByRole('listitem', { name: 'Adding a picture' })).toBeNull()
    expect(screen.getByRole('list', { name: 'Pictures' }).querySelectorAll('img')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
  })

  it('sends words written from outside (Live mode) in the same moment, before it has rendered them', () => {
    device(false)
    render(<InputBar daemonId="nas" sessionId="s1" />)
    let result = ''
    act(() => {
      draftBox.append({ daemonId: 'nas', sessionId: 's1' }, 'fix the login test')
      result = draftBox.send({ daemonId: 'nas', sessionId: 's1' }) // no render in between
    })
    expect(result).toBe('sent')
    expect(mutate.mock.calls[0]![0]).toEqual({ text: 'fix the login test', enter: true })
  })

  describe('mentions', () => {
    const mention: TokenSource = {
      label: 'Mention a session',
      at: (value, caret) => {
        const i = value.slice(0, caret).lastIndexOf('@')
        return i < 0 || /\s/.test(value.slice(i + 1, caret)) ? null : { start: i, query: value.slice(i + 1, caret) }
      },
      rows: () => [{ key: 'pm', label: 'PM', text: '@PM@p (pm1)' }],
    }
    const typeIn = (el: HTMLElement, value: string) => {
      fireEvent.change(el, { target: { value } })
      ;(el as HTMLTextAreaElement).setSelectionRange(value.length, value.length)
      fireEvent.select(el)
    }

    it('in the box, @ offers sessions and Enter inserts one, without sending', () => {
      device(false)
      render(<InputBar daemonId="nas" sessionId="s1" mention={mention} />)
      box().focus()
      typeIn(box(), 'ask @')
      expect(screen.getByRole('listbox', { name: 'Mention a session' })).toBeInTheDocument()
      fireEvent.keyDown(box(), { key: 'Enter' })
      expect(box()).toHaveValue('ask @PM@p (pm1) ')
      expect(mutate).not.toHaveBeenCalled()
      fireEvent.keyDown(box(), { key: 'Enter' }) // the menu closed: Enter sends
      expect(mutate.mock.calls[0]![0]).toEqual({ text: 'ask @PM@p (pm1)', enter: true }) // trimmed: checked live, Claude Code takes it as text
    })

    it("in a quote's reply too: Enter inserts there, and does not go on to the box", () => {
      device(false)
      render(<InputBar daemonId="nas" sessionId="s1" mention={mention} />)
      act(() => useDrafts.getState().addQuote('nas/s1', 'Pick a date'))
      typeIn(reply(), 'cc @')
      fireEvent.keyDown(reply(), { key: 'Enter' })
      expect(reply()).toHaveValue('cc @PM@p (pm1) ')
      expect(reply()).toHaveFocus()
    })
  })

  describe('slash commands', () => {
    const commands: TokenSource = {
      label: 'Slash commands used before',
      at: (value, caret) => (/^\/\S*$/.test(value) && caret > 0 ? { start: 0, query: value.slice(1) } : null),
      rows: () => [{ key: 'model', label: '/model opus', text: '/model opus' }],
    }
    const typeIn = (value: string) => {
      fireEvent.change(box(), { target: { value } })
      ;(box() as HTMLTextAreaElement).setSelectionRange(value.length, value.length)
      fireEvent.select(box())
    }

    it('Enter on the open list puts the command in the box and sends nothing; Enter again sends it', () => {
      device(false)
      render(<InputBar daemonId="nas" sessionId="s1" commands={commands} />)
      box().focus()
      typeIn('/')
      expect(screen.getByRole('listbox', { name: 'Slash commands used before' })).toBeInTheDocument()
      fireEvent.keyDown(box(), { key: 'Enter' })
      expect(box()).toHaveValue('/model opus ')
      expect(mutate).not.toHaveBeenCalled()
      fireEvent.keyDown(box(), { key: 'Enter' })
      expect(mutate.mock.calls[0]![0]).toEqual({ text: '/model opus', enter: true })
    })

    it('Esc closes the list and keeps the box as typed', () => {
      device(false)
      render(<InputBar daemonId="nas" sessionId="s1" commands={commands} />)
      box().focus()
      typeIn('/mo')
      fireEvent.keyDown(box(), { key: 'Escape' })
      expect(screen.queryByRole('listbox')).toBeNull()
      expect(box()).toHaveValue('/mo')
      expect(mutate).not.toHaveBeenCalled()
    })
  })
})

describe("the agent's suggested prompt", () => {
  const ctrlEnter = { key: 'Enter', code: 'Enter', ctrlKey: true } // ⌘↵ off a Mac (jsdom is none)

  it('shows in the empty box, and Ctrl+Enter sends it as it is', () => {
    render(<InputBar daemonId="nas" sessionId="s1" suggestion="yes, open it" />)
    const box = screen.getByRole('textbox', { name: 'Message the agent' })
    expect(box).toHaveAttribute('placeholder', 'Ctrl+↵ or Send: yes, open it')
    fireEvent.keyDown(box, ctrlEnter)
    expect(acceptSuggestion).toHaveBeenCalledWith('yes, open it')
    expect(mutate).not.toHaveBeenCalled()
  })

  it('with words in the box, Ctrl+Enter sends them, not the suggestion', () => {
    render(<InputBar daemonId="nas" sessionId="s1" suggestion="yes, open it" />)
    const box = screen.getByRole('textbox', { name: 'Message the agent' })
    fireEvent.change(box, { target: { value: 'no, wait' } })
    expect(box).toHaveAttribute('placeholder', 'Message the agent')
    fireEvent.keyDown(box, ctrlEnter)
    expect(acceptSuggestion).not.toHaveBeenCalled()
    expect(mutate).toHaveBeenCalledWith(expect.objectContaining({ text: 'no, wait' }), expect.anything())
  })

  it('without one, Ctrl+Enter on the empty box sends nothing', () => {
    render(<InputBar daemonId="nas" sessionId="s1" />)
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message the agent' }), ctrlEnter)
    expect(acceptSuggestion).not.toHaveBeenCalled()
    expect(mutate).not.toHaveBeenCalled()
  })

  it('the Send button takes it while the box is empty, a plain Send again once something is typed', () => {
    render(<InputBar daemonId="nas" sessionId="s1" suggestion="yes, open it" />)
    const button = screen.getByRole('button', { name: 'Send suggestion: yes, open it' })
    expect(button).toBeEnabled()
    fireEvent.click(button)
    expect(acceptSuggestion).toHaveBeenCalledWith('yes, open it')
    fireEvent.change(screen.getByRole('textbox', { name: 'Message the agent' }), { target: { value: 'no' } })
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
  })

  it('with none, Send stays disabled on the empty box', () => {
    render(<InputBar daemonId="nas" sessionId="s1" />)
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  })

  it('with Live on, Ctrl+Enter never takes it (it sends what is being said); Send still does', () => {
    render(<InputBar daemonId="nas" sessionId="s1" suggestion="yes, open it" keySends={false} />)
    const box = screen.getByRole('textbox', { name: 'Message the agent' })
    expect(box).toHaveAttribute('placeholder', 'Send takes: yes, open it') // no ⌘↵ promised
    fireEvent.keyDown(box, ctrlEnter) // as speech starts: the box still empty, the suggestion showing
    expect(acceptSuggestion).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Send suggestion: yes, open it' }))
    expect(acceptSuggestion).toHaveBeenCalledWith('yes, open it')
  })

  it('taken once: a second Ctrl+Enter sends nothing more, and the box is plain again until a new suggestion', () => {
    const { rerender } = render(<InputBar daemonId="nas" sessionId="s1" suggestion="yes, open it" />)
    const box = screen.getByRole('textbox', { name: 'Message the agent' })
    fireEvent.keyDown(box, ctrlEnter)
    fireEvent.keyDown(box, ctrlEnter)
    expect(acceptSuggestion).toHaveBeenCalledTimes(1)
    expect(box).toHaveAttribute('placeholder', 'Message the agent')
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    rerender(<InputBar daemonId="nas" sessionId="s1" suggestion={null} />) // the agent at work: none on screen
    rerender(<InputBar daemonId="nas" sessionId="s1" suggestion="yes, open it" />) // a new turn's, read anew
    fireEvent.keyDown(box, ctrlEnter)
    expect(acceptSuggestion).toHaveBeenCalledTimes(2)
  })

  it('a suggestion not taken says so with a ×, and goes by itself after a few seconds', () => {
    vi.useFakeTimers()
    acceptState.isError = true
    acceptState.error = new Error('it is not waiting at its prompt')
    render(<InputBar daemonId="nas" sessionId="s1" suggestion="yes, open it" />)
    expect(screen.getByText(/Not sent: it is not waiting at its prompt/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(acceptReset).toHaveBeenCalledTimes(1)
    act(() => void vi.advanceTimersByTime(6000))
    expect(acceptReset).toHaveBeenCalledTimes(2) // and by itself
    acceptState.isError = false
    acceptState.error = null
    vi.useRealTimers()
  })

  describe("a computer's keyboard drives the key pad while it shows and the box is empty", () => {
    const openPad = () => fireEvent.click(screen.getByRole('button', { name: /^Show keys/ }))
    const sentKeys = () => mutate.mock.calls.map(([body]) => (body as { key?: string }).key).filter(Boolean)

    it('an arrow goes to the agent, shown pressed while held, and repeats; Enter sends Enter, not a message', () => {
      device(false)
      render(<InputBar daemonId="nas" sessionId="pad1" />)
      openPad()
      fireEvent.keyDown(box(), { key: 'ArrowUp' })
      expect(screen.getByRole('button', { name: 'Up' })).toHaveAttribute('data-held')
      fireEvent.keyDown(box(), { key: 'ArrowUp', repeat: true })
      fireEvent.keyUp(box(), { key: 'ArrowUp' })
      expect(screen.getByRole('button', { name: 'Up' })).not.toHaveAttribute('data-held')
      fireEvent.keyDown(box(), { key: 'Enter' })
      fireEvent.keyDown(box(), { key: 'Tab', shiftKey: true })
      expect(sentKeys()).toEqual(['Up', 'Up', 'Enter', 'BTab'])
      expect(mutate.mock.calls.every(([body]) => !(body as { text?: string }).text)).toBe(true) // no message
    })

    it('Escape goes to the agent and stops there: nothing else closes on it', () => {
      device(false)
      const outside = vi.fn()
      document.addEventListener('keydown', outside)
      render(<InputBar daemonId="nas" sessionId="pad2" />)
      openPad()
      fireEvent.keyDown(box(), { key: 'Escape' })
      document.removeEventListener('keydown', outside)
      expect(sentKeys()).toEqual(['Escape'])
      expect(outside).not.toHaveBeenCalled()
      expect(screen.getByRole('toolbar', { name: 'Keys' })).toBeInTheDocument()
    })

    it('with text in the box, the keys edit and send it as always', () => {
      device(false)
      render(<InputBar daemonId="nas" sessionId="pad3" />)
      openPad()
      fireEvent.change(box(), { target: { value: 'hello' } })
      fireEvent.keyDown(box(), { key: 'ArrowLeft' })
      expect(mutate).not.toHaveBeenCalled()
      fireEvent.keyDown(box(), { key: 'Enter' })
      expect(mutate).toHaveBeenCalledTimes(1)
      expect(sentKeys()).toEqual([]) // the message, not a key
    })

    it('not ^C nor ^U, not with the pad closed, not keys the session lacks, and never on a phone', () => {
      device(false)
      const { unmount } = render(<InputBar daemonId="nas" sessionId="pad4" keys={['Escape']} />)
      fireEvent.keyDown(box(), { key: 'Escape' }) // the pad closed
      openPad()
      fireEvent.keyDown(box(), { key: 'c', ctrlKey: true })
      fireEvent.keyDown(box(), { key: 'u', ctrlKey: true })
      fireEvent.keyDown(box(), { key: 'ArrowUp' }) // a Remote Control session: only Escape
      expect(sentKeys()).toEqual([])
      fireEvent.keyDown(box(), { key: 'Escape' })
      expect(sentKeys()).toEqual(['Escape'])
      unmount()
      encoding = undefined
      mutate.mockClear()
      device(true)
      render(<InputBar daemonId="nas" sessionId="pad5" />)
      openPad()
      fireEvent.keyDown(box(), { key: 'ArrowUp' })
      fireEvent.keyDown(box(), { key: 'Enter' })
      expect(mutate).not.toHaveBeenCalled()
    })

    it('a prompt answered in the terminal: the pad opens once for it, and digits in the empty box go as keys', () => {
      device(false)
      const { rerender } = render(<InputBar daemonId="nas" sessionId="pad7" promptKeys="r1" promptDigits />)
      expect(screen.getByRole('toolbar', { name: 'Keys' })).toBeInTheDocument() // opened for it
      fireEvent.keyDown(box(), { key: '1' }) // as it appears: meant for what was there before
      promptArmed()
      fireEvent.keyDown(box(), { key: '2' })
      fireEvent.keyDown(box(), { key: 'ArrowDown' })
      fireEvent.keyDown(box(), { key: 'Enter' })
      expect(sentKeys()).toEqual(['2', 'Down', 'Enter'])
      fireEvent.click(screen.getByRole('button', { name: /^Hide keys/ }))
      rerender(<InputBar daemonId="nas" sessionId="pad7" promptKeys="r1" promptDigits />)
      expect(screen.queryByRole('toolbar', { name: 'Keys' })).toBeNull() // closed by the owner: stays closed
      fireEvent.keyDown(box(), { key: '3' }) // the digits still go, the prompt still waits
      expect(sentKeys()).toEqual(['2', 'Down', 'Enter', '3'])
      rerender(<InputBar daemonId="nas" sessionId="pad7" promptKeys="r2" promptDigits />)
      expect(screen.getByRole('toolbar', { name: 'Keys' })).toBeInTheDocument() // the next prompt opens it again
    })

    it("digits are text otherwise: no prompt, text in the box, an agent whose dialogs don't pick by number, a session that takes only Escape", () => {
      device(false)
      promptArmed()
      const { unmount } = render(<InputBar daemonId="nas" sessionId="pad8" promptDigits />)
      openPad()
      fireEvent.keyDown(box(), { key: '1' })
      unmount()
      const second = render(<InputBar daemonId="nas" sessionId="pad9" promptKeys="r1" promptDigits />)
      fireEvent.change(box(), { target: { value: 'pick ' } })
      fireEvent.keyDown(box(), { key: '1' })
      second.unmount()
      const third = render(<InputBar daemonId="nas" sessionId="pad11" promptKeys="r1" />)
      fireEvent.keyDown(box(), { key: '1' })
      third.unmount()
      render(<InputBar daemonId="nas" sessionId="pad10" promptKeys="r1" promptDigits keys={['Escape']} />)
      fireEvent.keyDown(box(), { key: '1' })
      expect(sentKeys()).toEqual([])
    })

    it('says so on the + button, on a computer', () => {
      device(false)
      render(<InputBar daemonId="nas" sessionId="pad6" />)
      expect(screen.getByRole('button', { name: /^Show keys/ }).title).toContain('Keyboard drives these keys while the box is empty')
    })
  })
})

describe('attachChoices', () => {
  it('decides by the pointer and what the session takes, never the width', () => {
    expect(attachChoices({ touch: true, images: true })).toEqual({ photos: true, camera: true, file: true })
    expect(attachChoices({ touch: false, images: true })).toEqual({ photos: true, camera: false, file: true })
    expect(attachChoices({ touch: true, images: false })).toEqual({ photos: false, camera: false, file: true })
  })
})
