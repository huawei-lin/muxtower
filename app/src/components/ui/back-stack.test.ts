import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LAYER_MARK, TAKE_BACK_MS, openLayer, openLayers, resetBackStack } from './back-stack'

// jsdom's history is real: pushState adds entries, back() traverses them and fires popstate a task later.
const mark = () => (history.state as Record<string, unknown> | null)?.[LAYER_MARK] ?? 0
const nextPop = () => new Promise<void>((done) => window.addEventListener('popstate', () => setTimeout(done, 0), { once: true }))
/** The system Back: one entry back, and the stack's answer to it. */
async function pressBack() {
  const popped = nextPop()
  history.back()
  await popped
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
    const closed = vi.fn()
    openLayer(closed)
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
    const sheet = vi.fn()
    const preview = vi.fn()
    openLayer(sheet)
    openLayer(preview)
    await pressBack()
    expect(preview).toHaveBeenCalledOnce()
    expect(sheet).not.toHaveBeenCalled()
    await pressBack()
    expect(sheet).toHaveBeenCalledOnce()
    expect(openLayers()).toBe(0)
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
    const outer = vi.fn()
    openLayer(outer)
    const innerMark = (() => {
      const release = openLayer(() => {})
      return { release, id: mark() }
    })()
    const popped = nextPop()
    innerMark.release()
    await popped
    expect(outer).not.toHaveBeenCalled()
    expect(openLayers()).toBe(1)
    expect(mark()).not.toBe(innerMark.id)
    await pressBack()
    expect(outer).toHaveBeenCalledOnce()
  })

  it('one closing as another opens in its place (a menu item opening a dialog): the entry is handed on', async () => {
    const release = openLayer(() => {})
    const before = where()
    const pushed = vi.spyOn(history, 'pushState')
    const back = vi.spyOn(history, 'back')
    release()
    const dialog = vi.fn()
    openLayer(dialog)
    await settle()
    expect(pushed).not.toHaveBeenCalled()
    expect(back).not.toHaveBeenCalled()
    expect(history.length).toBe(before.length)
    expect(mark()).not.toBe(before.mark)
    await pressBack()
    expect(dialog).toHaveBeenCalledOnce()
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
    await pressBack() // onto the overlay's entry: nothing shows there
    await vi.waitFor(() => expect(mark()).toBe(0)) // stepped over by the stack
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
    const palette = vi.fn()
    openLayer(palette)
    history.pushState({ router: 1 }, '', '/#/settings')
    await pressBack() // the page goes back; the layer's entry is reached, the layer still open
    expect(palette).not.toHaveBeenCalled()
    expect(location.hash).toBe('#/')
    await pressBack()
    expect(palette).toHaveBeenCalledOnce()
  })

  it('Forward onto the entry of a layer Back closed: stepped back over', async () => {
    openLayer(() => {})
    await pressBack()
    const popped = nextPop()
    history.forward()
    await popped
    await vi.waitFor(() => expect(mark()).toBe(0)) // the stack's step back
    expect(openLayers()).toBe(0)
  })

  it('our own take-back merged with the reader’s Back into one popstate: handled as theirs, nothing ignored later', async () => {
    const outer = vi.fn()
    openLayer(outer)
    const inner = openLayer(() => {})
    // The browser merges our back() with the reader's: one traversal, two entries down, one popstate.
    const realGo = history.go.bind(history)
    vi.spyOn(history, 'back').mockImplementation(() => realGo(-2))
    const popped = nextPop()
    inner() // closed by its X: its entry taken back (the back() above)
    await popped
    expect(outer).toHaveBeenCalledOnce() // landed under the outer layer: the reader's Back closed it
    expect(openLayers()).toBe(0)
  })

  it('a popstate of ours that never comes: the reader’s next Backs still close the layers, one each', async () => {
    vi.useFakeTimers()
    openLayer(() => {})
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
