// A phone's keyboard going down as text is selected in the conversation (the message box lost the focus), and
// coming up again for Reply: the text stays under the finger. The keyboard is played by the viewport's
// height, as Chrome on Android resizes the page for it (`interactive-widget=resizes-content`). On the demo's
// made-up hub.
import { expect, test, type Browser, type Locator, type Page } from '@playwright/test'
import { DEMO } from './demo'

const WIDTH = 360
const KEYBOARD_UP = 520
const KEYBOARD_DOWN = 860

test.setTimeout(90_000) // a cold dev server

/** The conversations played: a short one, every row in the page; and a long one (400 items), drawn only
 *  where it is seen (`VirtualRows`). */
const SCENES = [
  { name: 'short', path: '#/d/demo/s/web-app', pick: true },
  { name: 'long', path: '?long=400#/d/demo/s/plan-launch', pick: false },
]
let scene = SCENES[0]!

async function conversation(browser: Browser, height: number) {
  const context = await browser.newContext({ viewport: { width: WIDTH, height }, hasTouch: true, isMobile: true })
  const page = await context.newPage()
  await page.goto(`${DEMO}${scene.path}`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 }) // a cold dev server's first page
  if (scene.pick) await page.getByRole('radio', { name: 'Conversation' }).click()
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log).toBeVisible()
  await expect.poll(() => log.evaluate((el) => el.scrollHeight > el.clientHeight + 200)).toBe(true)
  await log.evaluate((el) => (el.scrollTop = el.scrollHeight)) // reading the latest, as when typing
  return { page, log }
}

/** Selects the first word of the last paragraph wholly in view whose top is at least `from` px into the
 *  log (as a long press does), and marks that paragraph `data-picked`. Gives where the word's bottom is
 *  below the paragraph's top. */
function select(log: Locator, from: number) {
  return log.evaluate((el, from) => {
    const box = el.getBoundingClientRect()
    const shown = [...el.querySelectorAll('p')].filter((p) => {
      const r = p.getBoundingClientRect()
      return r.top >= box.top + from && r.bottom <= box.bottom - 4 && (p.textContent ?? '').trim().length > 12
    })
    const p = shown.at(-1)!
    p.dataset.picked = ''
    const text = [...p.childNodes].find((n) => n.nodeType === Node.TEXT_NODE && (n.textContent ?? '').trim().length > 4)!
    document.getSelection()!.setBaseAndExtent(text, 0, text, text.textContent!.indexOf(' ') > 0 ? text.textContent!.indexOf(' ') : 4)
    return document.getSelection()!.getRangeAt(0).getBoundingClientRect().bottom - p.getBoundingClientRect().top
  }, from)
}

/** Whether the selected word (`word`: its bottom below its paragraph's top) is inside the log's box. */
async function inView(log: Locator, word: number) {
  const [p, l] = [(await log.page().locator('[data-picked]').boundingBox())!, (await log.boundingBox())!]
  return p.y >= l.y && p.y + word <= l.y + l.height + 0.5
}

/** The picked paragraph's top on screen. */
const top = (page: Page) => page.evaluate(() => Math.round(document.querySelector('[data-picked]')!.getBoundingClientRect().top))

for (const played of SCENES)
  test.describe(`${played.name} conversation`, () => {
    test.beforeEach(() => void (scene = played))

    test('phone: the selection stays put as the keyboard goes down, and its text in view as Reply brings it back', async ({ browser }) => {
      const { page, log } = await conversation(browser, KEYBOARD_UP)
      const word = await select(log, 20)
      const at = await top(page)

      await page.setViewportSize({ width: WIDTH, height: KEYBOARD_DOWN })
      await expect.poll(() => top(page)).toBe(at)
      await expect(page.getByRole('button', { name: 'Reply', exact: true })).toBeVisible()

      await page.getByRole('button', { name: 'Reply', exact: true }).tap()
      await expect(page.getByRole('textbox', { name: 'Reply to this quote' })).toBeFocused()
      await page.setViewportSize({ width: WIDTH, height: KEYBOARD_UP })
      // In view (the quote now above the message box takes room too: it moves no further than that needs).
      await expect.poll(() => inView(log, word)).toBe(true)
      await page.context().close()
    })

    test('phone: text selected low on the screen stays in view as Reply brings the keyboard up', async ({ browser }) => {
      const { page, log } = await conversation(browser, KEYBOARD_DOWN)
      const logBox = (await log.boundingBox())!
      const word = await select(log, logBox.height - 160)
      await expect(page.getByRole('button', { name: 'Reply', exact: true })).toBeVisible()

      await page.getByRole('button', { name: 'Reply', exact: true }).tap()
      await page.setViewportSize({ width: WIDTH, height: KEYBOARD_UP })
      await expect.poll(() => inView(log, word)).toBe(true)
      await page.context().close()
    })
  })

// The list from the keyboard: a row is one stop (its link; nothing inside it takes the focus, its marks open
// with it), and the ⋯ that shows beside it with a mouse the only other.
test('desktop: Tab stops once on each row link, never inside it', async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 900 } })).newPage()
  await page.goto(DEMO)
  await expect(page.locator('a[data-row-link]').first()).toBeVisible({ timeout: 20_000 })
  await page.locator('a[data-row-link]').first().focus()
  const stops: { row: string | null; link: boolean; inside: boolean }[] = []
  for (let i = 0; i < 24; i++) {
    stops.push(
      await page.evaluate(() => {
        const el = document.activeElement!
        const link = el.closest('[data-row-link]')
        return { row: el.closest('[data-row]')?.getAttribute('data-row') ?? null, link: el === link, inside: link !== null && el !== link }
      }),
    )
    await page.keyboard.press('Tab')
  }
  expect(stops.filter((s) => s.inside)).toEqual([])
  const rows = stops.filter((s) => s.row !== null)
  expect(rows.filter((s) => s.link).length).toBeGreaterThan(5)
  const perRow = new Map<string, number>()
  for (const s of rows) if (s.link) perRow.set(s.row!, (perRow.get(s.row!) ?? 0) + 1)
  for (const [row, n] of perRow) expect(n, row).toBe(1)
})
