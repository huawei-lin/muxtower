import { renderHook } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LAYER_MARK, TAKE_BACK_MS, openLayer, openLayers, resetBackStack, useBackLayer } from './back-stack'

// jsdom's history is real: pushState adds entries, back() traverses them and fires popstate a task later.
const mark = () => (history.state as Record<string, unknown> | null)?.[LAYER_MARK] ?? 0
/** The next `n` popstates, each answered by the stack (its listener was there first). */
const pops = (n: number) =>
  new Promise<void>((done) => {
    const seen = () => {
      if (--n) return
      window.removeEventListener('popstate', seen)
      setTimeout(done, 0)
    }
    window.addEventListener('popstate', seen)
  })
const nextPop = () => pops(1)
/** Past the frame after which the stack gives a layer that is still open a fresh entry: asked for after the stack
 *  asked for its own, so it comes after it, however slow the machine. */
const pastRearm = () => new Promise<void>((done) => requestAnimationFrame(() => setTimeout(done, 0)))
/** The system Back: one entry back, and all of the stack's answer to it. */
async function pressBack() {
  const popped = nextPop()
  history.back()
  await popped
  await pastRearm()
}
/** An overlay as the app's are: closed by Back, it is gone (its layer released) at once. One that is not has
 *  refused, and is a layer again a frame later. */
function overlay() {
  const closed = vi.fn()
  const release = openLayer(() => {
    closed()
    release()
  })
  return { closed, release }
}
const settle = () => new Promise((done) => setTimeout(done, TAKE_BACK_MS + 30))
/** Where history is: its length and the entry's mark. */
const where = () => ({ length: history.length, mark: mark() })

let base: number
beforeEach(() => {
  resetBackStack()
  history.replaceState(null, '', '/#/') // a page of its own, unmarked
  base = history.length
})
afterEach(() => {
  resetBackStack()
  vi.restoreAllMocks()
})

describe('the back stack', () => {
  it('opening pushes a marked entry at the same address', () => {
    const before = location.href
    openLayer(() => {})
    expect(history.length).toBe(base + 1)
    expect(location.href).toBe(before)
    expect(mark()).toBeGreaterThan(0)
  })

  it('Back closes the top layer, and nothing else; a second Back leaves the page as usual', async () => {
    const { closed } = overlay()
    await pressBack()
    expect(closed).toHaveBeenCalledOnce()
    expect(openLayers()).toBe(0)
    expect(mark()).toBe(0)
    const leave = vi.fn()
    window.addEventListener('popstate', leave, { once: true })
    await pressBack() // nothing open: the page's own Back (the stack does nothing to it)
    expect(leave).toHaveBeenCalledOnce()
  })

  it('nested layers unwind one per Back', async () => {
    const sheet = overlay()
    const preview = overlay()
    await pressBack()
    expect(preview.closed).toHaveBeenCalledOnce()
    expect(sheet.closed).not.toHaveBeenCalled()
    await pressBack()
    expect(sheet.closed).toHaveBeenCalledOnce()
    expect(openLayers()).toBe(0)
  })

  it('a layer still open a frame after Back asked it to close (busy) has a fresh entry: the next Back asks again', async () => {
    const busy = vi.fn()
    openLayer(busy)
    const before = where()
    await pressBack()
    expect(openLayers()).toBe(1)
    expect(where().length).toBe(before.length)
    expect(mark()).toBeGreaterThan(before.mark as number)
    await pressBack()
    expect(busy).toHaveBeenCalledTimes(2)
  })

  it('an overlay of the app (`useBackLayer`) is gone before that frame: never taken for one that refused', async () => {
    const { unmount } = renderHook(() => {
      const [open, setOpen] = useState(true)
      useBackLayer(open, () => setOpen(false))
    })
    const pushed = vi.spyOn(history, 'pushState')
    const popped = new Promise<number>((done) => window.addEventListener('popstate', () => queueMicrotask(() => done(openLayers()))))
    const frame = vi.spyOn(window, 'requestAnimationFrame').mockImplementation(() => 0) // no frame has come yet
    history.back()
    expect(await popped).toBe(0)
    expect(frame).toHaveBeenCalledOnce()
    ;(frame.mock.calls[0]![0] as () => void)() // it comes: nothing is left to open again
    await settle()
    expect(pushed).not.toHaveBeenCalled()
    unmount()
  })

  it('closed by the page (X, Esc): its entry is taken back, so the next Back is not swallowed', async () => {
    const release = openLayer(() => {})
    const at = history.length
    const popped = nextPop()
    release()
    await popped
    expect(mark()).toBe(0) // back on the page's own entry
    expect(history.length).toBe(at) // (forward entries stay until the next push replaces them)
    const pushed = vi.spyOn(history, 'pushState')
    openLayer(() => {})
    expect(pushed).toHaveBeenCalledOnce() // a fresh entry over the page's, not over a stale one
  })

  it('a layer closed again after Back closed it does nothing more', async () => {
    const back = vi.spyOn(history, 'back')
    const release = openLayer(() => release())
    await pressBack()
    back.mockClear()
    release()
    await settle()
    expect(back).not.toHaveBeenCalled()
  })

  it('a nested pair closed by the page at once (the sheet unmounting the preview, parent first): both taken back in one go', async () => {
    const go = vi.spyOn(history, 'go')
    const sheet = openLayer(() => {})
    const preview = openLayer(() => {})
    const popped = nextPop()
    sheet()
    preview()
    await popped
    expect(go).toHaveBeenCalledWith(-2)
    expect(mark()).toBe(0)
  })

  it('the inner layer closed by the page: only its entry taken back, the outer stays open', async () => {
    const outer = overlay()
    const innerMark = (() => {
      const release = openLayer(() => {})
      return { release, id: mark() }
    })()
    const popped = nextPop()
    innerMark.release()
    await popped
    expect(outer.closed).not.toHaveBeenCalled()
    expect(openLayers()).toBe(1)
    expect(mark()).not.toBe(innerMark.id)
    await pressBack()
    expect(outer.closed).toHaveBeenCalledOnce()
  })

  it('one closing as another opens in its place (a menu item opening a dialog): the entry is handed on', async () => {
    const release = openLayer(() => {})
    const before = where()
    const pushed = vi.spyOn(history, 'pushState')
    const back = vi.spyOn(history, 'back')
    release()
    const dialog = overlay()
    await settle()
    expect(pushed).not.toHaveBeenCalled()
    expect(back).not.toHaveBeenCalled()
    expect(history.length).toBe(before.length)
    expect(mark()).not.toBe(before.mark)
    await pressBack()
    expect(dialog.closed).toHaveBeenCalledOnce()
    expect(mark()).toBe(0)
  })

  it('closed by a route change: nothing taken back; Back from the new page steps over the stale entry', async () => {
    const release = openLayer(() => {})
    history.pushState({ router: 1 }, '', '/#/settings') // the router's navigation
    const back = vi.spyOn(history, 'back')
    release()
    await settle()
    expect(back).not.toHaveBeenCalled()
    back.mockRestore()
    const both = pops(2) // onto the overlay's entry, where nothing shows, and the stack's step over it
    history.back()
    await both
    expect(mark()).toBe(0)
    expect(location.hash).toBe('#/')
  })

  it('closed by a link followed inside the overlay: nothing taken back (the router has the entry)', async () => {
    const dialog = document.createElement('div')
    dialog.setAttribute('role', 'dialog')
    dialog.innerHTML = '<a href="#/?view=archived">Archived</a>'
    document.body.append(dialog)
    const link = dialog.querySelector('a')!
    link.addEventListener('click', (e) => e.preventDefault())
    const release = openLayer(() => {})
    const back = vi.spyOn(history, 'back')
    const go = vi.spyOn(history, 'go')
    link.click()
    release()
    await settle()
    expect(back).not.toHaveBeenCalled()
    expect(go).not.toHaveBeenCalled()
    dialog.remove()
  })

  it('a layer that stays open across a route change is closed by the Back after the page’s own', async () => {
    const palette = overlay()
    history.pushState({ router: 1 }, '', '/#/settings')
    await pressBack() // the page goes back; the layer's entry is reached, the layer still open
    expect(palette.closed).not.toHaveBeenCalled()
    expect(location.hash).toBe('#/')
    await pressBack()
    expect(palette.closed).toHaveBeenCalledOnce()
  })

  it('Forward onto the entry of a layer Back closed: stepped back over', async () => {
    overlay()
    await pressBack()
    const both = pops(2) // onto the entry, and the stack's step back
    history.forward()
    await both
    expect(mark()).toBe(0)
    expect(openLayers()).toBe(0)
  })

  it('our own take-back merged with the reader’s Back into one popstate: handled as theirs, nothing ignored later', async () => {
    const outer = overlay()
    const inner = openLayer(() => {})
    // The browser merges our back() with the reader's: one traversal, two entries down, one popstate.
    const realGo = history.go.bind(history)
    vi.spyOn(history, 'back').mockImplementation(() => realGo(-2))
    const popped = nextPop()
    inner() // closed by its X: its entry taken back (the back() above)
    await popped
    expect(outer.closed).toHaveBeenCalledOnce() // landed under the outer layer: the reader's Back closed it
    expect(openLayers()).toBe(0)
  })

  it('a popstate of ours that never comes: the reader’s next Backs still close the layers, one each', async () => {
    vi.useFakeTimers()
    overlay()
    const release = openLayer(() => {})
    vi.spyOn(history, 'back').mockImplementation(() => {}) // ours, lost
    release()
    vi.advanceTimersByTime(TAKE_BACK_MS + 600)
    vi.useRealTimers()
    vi.mocked(history.back).mockRestore()
    // The inner's entry was never taken back: the reader's Back lands from it onto the outer's own entry (closing
    // nothing open), and the next one closes the outer: no Back of theirs is swallowed.
    await pressBack()
    expect(openLayers()).toBe(1)
    await pressBack()
    expect(openLayers()).toBe(0)
  })
})
