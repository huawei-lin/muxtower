// A long conversation (the demo's "Plan the launch" grown to 400 items over 20 days, `?long=400`) is drawn
// only where it is seen (`VirtualRows`): what the reader does with it still works as with every row in the
// page. On the demo's made-up hub.
import { expect, test, type Locator, type Page } from '@playwright/test'
import { ROW_GAP } from '../src/components/ui/row-anchor'
import { openDemo } from './demo'

const LAST = 400

async function open(page: Page) {
  await page.setViewportSize({ width: 1280, height: 900 })
  await openDemo(page, `?long=${LAST}#/d/demo/s/plan-launch`)
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log.locator(`[data-seq="${LAST}"]`)).toBeVisible()
  return log
}

/** How far the log is from its end (px). */
const fromEnd = (log: Locator) => log.evaluate((el) => Math.round(el.scrollHeight - el.clientHeight - el.scrollTop))
/** The rows drawn. */
const drawn = (log: Locator) => log.locator('[data-index]').count()
/** The first message wholly in view: its seq and its top on screen. */
const firstInView = (log: Locator) =>
  log.evaluate((el) => {
    const top = el.getBoundingClientRect().top
    const row = [...el.querySelectorAll<HTMLElement>('[data-seq]')].find((r) => r.getBoundingClientRect().top >= top)!
    return { seq: row.dataset.seq!, top: Math.round(row.getBoundingClientRect().top) }
  })
/** Records the reader's place once the virtual rows are laid out at their measured sizes. */
async function measuredPosition(log: Locator) {
  let read!: { seq: string; top: number }
  await expect
    .poll(async () => {
      const position = await log.evaluate(async (el, gap) => {
        const sample = () => {
          const { top, bottom } = el.getBoundingClientRect()
          const rows = [...el.querySelectorAll<HTMLElement>('[data-index]')]
          const rects = rows.map((row) => row.getBoundingClientRect())
          if (!rects.length || rects[0]!.top > top || rects.at(-1)!.bottom < bottom) return
          // VirtualRows positions each row after the rounded measured height and its gap.
          // While the estimates are still in use, adjacent rows can overlap or leave a larger gap.
          if (rects.some((rect, i) => i > 0 && rect.top - rects[i - 1]!.top !== Math.round(rects[i - 1]!.height) + gap)) return
          const row = [...el.querySelectorAll<HTMLElement>('[data-seq]')].find((row) => {
            const y = row.getBoundingClientRect().top
            return y >= top && y < bottom
          })
          if (row) return { seq: row.dataset.seq!, top: row.getBoundingClientRect().top, offset: el.scrollTop }
        }
        const before = sample()
        if (!before) return
        // A measurement correction can update the scroll offset and the row transforms together.
        await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()))
        const after = sample()
        if (after?.seq === before.seq && after.top === before.top && after.offset === before.offset)
          return { seq: after.seq, top: Math.round(after.top) }
      }, ROW_GAP)
      if (!position) return false
      read = position
      return true
    })
    .toBe(true)
  return read
}

const topOf = (log: Locator, seq: string) =>
  log.evaluate((el, seq) => Math.round(el.querySelector(`[data-seq="${seq}"]`)!.getBoundingClientRect().top), seq)
const newMessages = (page: Page) => page.getByRole('button', { name: 'New messages' })

test('opens at its end, with only the rows around it drawn', async ({ page }) => {
  const log = await open(page)
  await expect.poll(() => fromEnd(log)).toBeLessThanOrEqual(1)
  await expect(log.locator(`[data-seq="${LAST}"]`)).toBeInViewport()
  expect(await drawn(log)).toBeLessThan(60)
  await expect(newMessages(page)).toHaveCount(0)
  // The rows come in as it is scrolled: the first message is there at the top.
  await log.evaluate((el) => (el.scrollTop = 0))
  await expect(log.locator('[data-seq="1"]')).toBeInViewport()
  expect(await drawn(log)).toBeLessThan(60)
})

test('follows new messages at its end; scrolled up, says so, and New messages takes it back', async ({ page }) => {
  const log = await open(page)
  const box = page.getByPlaceholder('Message the agent')
  await expect.poll(() => fromEnd(log)).toBeLessThanOrEqual(1)
  await log.evaluate((el) => (el.scrollTop = el.scrollHeight - el.clientHeight - 10))
  await expect.poll(() => fromEnd(log)).toBe(10)
  await box.fill('One more thing: the FAQ link.')
  await box.press('Enter')
  await expect(log.locator(`[data-seq="${LAST + 1}"]`)).toHaveText(/One more thing: the FAQ link\./)
  // The demo's desktop-app session answers 4.6 s after the message shows (held for Deliver 3 s, then 1.6 s of
  // work): the default 5 s leaves a loaded machine no time to deliver it.
  await expect(log.locator(`[data-seq="${LAST + 2}"]`)).toBeInViewport({ timeout: 15_000 })
  await expect.poll(() => fromEnd(log)).toBeLessThanOrEqual(1)
  await expect(newMessages(page)).toHaveCount(0)

  await log.evaluate((el) => (el.scrollTop = el.scrollHeight / 2))
  const read = await measuredPosition(log)
  await box.fill('And the footer.')
  await box.press('Enter')
  await expect(newMessages(page)).toBeVisible()
  await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
  expect(await topOf(log, read.seq)).toBe(read.top) // left where it was read
  await newMessages(page).click()
  await expect(log.locator(`[data-seq="${LAST + 3}"]`).filter({ hasText: 'And the footer.' })).toBeInViewport()
  await expect.poll(() => fromEnd(log)).toBeLessThanOrEqual(1)
})

test('a selected row stays drawn when scrolled far away, and Reply quotes it', async ({ page }) => {
  const log = await open(page)
  const picked = await log.evaluate((el) => {
    const p = [...el.querySelectorAll('[data-seq] p')].filter((p) => (p.textContent ?? '').length > 20).at(-1)!
    p.setAttribute('data-picked', '')
    const text = [...p.childNodes].find((n) => n.nodeType === Node.TEXT_NODE && (n.textContent ?? '').trim().length > 8)!
    document.getSelection()!.setBaseAndExtent(text, 0, text, 8)
    return document.getSelection()!.toString()
  })
  await expect(page.getByRole('button', { name: 'Reply', exact: true })).toBeVisible()
  await log.evaluate((el) => (el.scrollTop = 0))
  await expect(log.locator('[data-seq="1"]')).toBeInViewport()
  // Far out of view, still in the page, still selected.
  expect(await log.locator('[data-picked]').count()).toBe(1)
  expect(await page.evaluate(() => document.getSelection()!.toString())).toBe(picked)
  await log.evaluate((el) => (el.scrollTop = el.scrollHeight))
  await expect(log.locator('[data-picked]')).toBeInViewport()
  await page.getByRole('button', { name: 'Reply', exact: true }).click()
  await expect(page.getByRole('textbox', { name: 'Reply to this quote' })).toBeFocused()
})

test('a picture that loads above the view moves nothing on screen', async ({ page }) => {
  // The demo shares the same asset across these rows. Hold its response until the reader's place is
  // recorded, so even an earlier row asking for it cannot fill the image cache before the test is ready.
  let releasePicture!: () => void
  const ready = new Promise<void>((resolve) => {
    releasePicture = resolve
  })
  await page.route(
    (url) => url.pathname.endsWith('/billing-vat.png'),
    async (route) => {
      if (route.request().resourceType() === 'fetch') await ready
      await route.continue()
    },
  )

  try {
    const log = await open(page)
    await log.evaluate((el) => (el.scrollTop = el.scrollHeight / 2))
    const found = await log.evaluate(async (el) => {
      const frame = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
      for (let i = 0; i < 200; i++) {
        const loading = [...el.querySelectorAll<HTMLElement>('[data-index]')].find((r) => r.textContent?.includes('billing-vat.png'))
        if (loading && !loading.querySelector('img')) {
          el.scrollTop += loading.getBoundingClientRect().bottom - el.getBoundingClientRect().top + 8
          loading.dataset.loading = ''
          return true
        }
        el.scrollTop -= 300
        await frame()
      }
      return false
    })
    expect(found).toBe(true)
    const pictureRow = log.locator('[data-loading]')
    await expect
      .poll(() =>
        pictureRow.evaluate((row) => {
          const view = row.closest('[role="log"]')!
          return view.getBoundingClientRect().top - row.getBoundingClientRect().bottom
        }),
      )
      .toBeGreaterThanOrEqual(0)

    const first = await firstInView(log)
    releasePicture()
    const grew = pictureRow.locator('img')
    await expect(grew).toBeAttached({ timeout: 20_000 })
    await expect.poll(() => grew.evaluate((img) => (img as HTMLImageElement).complete)).toBe(true)
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
    expect(Math.abs((await topOf(log, first.seq)) - first.top)).toBeLessThanOrEqual(1)
  } finally {
    releasePicture()
  }
})

test("a message's time shows on a click, in the gap above it, on none of its text", async ({ page }) => {
  const log = await open(page)
  const row = log.locator('[data-time]').last()
  const card = page.locator('[data-time-card]')
  await row.hover({ position: { x: 4, y: 4 } })
  await page.waitForTimeout(800)
  await expect(card).toHaveCount(0) // a resting mouse shows nothing
  await row.click({ position: { x: 4, y: 4 } })
  await expect(card).toBeVisible()
  const [r, c] = [(await row.boundingBox())!, (await card.boundingBox())!]
  // Between the rows: its bottom at the message's top, its top no higher than the gap above.
  expect(c.y + c.height).toBeLessThanOrEqual(r.y + 0.5)
  expect(c.y).toBeGreaterThanOrEqual(r.y - ROW_GAP - 0.5)
  await row.click({ position: { x: 4, y: 4 } })
  await expect(card).toHaveCount(0)
  // The day separators are drawn with their rows, and open in place to the whole time.
  const mark = log.locator('[data-time-divider] > span:not([aria-hidden])').filter({ visible: true }).last() // one in view, not a row drawn beyond it
  await expect(mark).toBeVisible()
  const short = await mark.textContent()
  await mark.hover()
  await expect(mark).toHaveText(/\d{4}, \d\d:\d\d:\d\d$/)
  await page.mouse.move(0, 0)
  await expect(mark).toHaveText(short!)
})

test('a search leads to an early message: drawn, in view and outlined', async ({ page }) => {
  const log = await open(page)
  await page.keyboard.press('Control+KeyK')
  await page.getByRole('combobox').fill('Brazil price round')
  const hit = page.getByRole('option', { name: /Brazil price round/ }).first()
  await expect(hit).toBeVisible({ timeout: 10_000 })
  // Each frame from the click on, in the page (a round trip each would outlast the outline on a loaded
  // machine): where the message is on screen, and whether it is outlined as it lands.
  await page.evaluate(() => {
    const seen = { tops: [] as number[], outlined: false }
    Object.assign(window, { found: seen })
    const frame = () => {
      const row = [...document.querySelectorAll<HTMLElement>('[role="log"] [data-seq]')].find((r) =>
        r.textContent?.includes('Why does the Brazil price round differently?'),
      )
      const box = row?.getBoundingClientRect()
      if (row && box && box.bottom > 0 && box.top < innerHeight) {
        if (!seen.tops.length) seen.outlined = !!row.querySelector('[class*="ring-accent"]')
        seen.tops.push(Math.round(box.top))
      }
      if (seen.tops.length < 20) requestAnimationFrame(frame)
    }
    requestAnimationFrame(frame)
  })
  await hit.click()
  const found = log.locator('[data-seq]').filter({ hasText: 'Why does the Brazil price round differently?' }).first()
  await expect(found).toBeInViewport()
  expect(Number(await found.getAttribute('data-seq'))).toBeLessThan(LAST)
  const seen = () => page.evaluate(() => (window as unknown as { found: { tops: number[]; outlined: boolean } }).found)
  await expect.poll(async () => (await seen()).tops.length).toBe(20)
  const { tops, outlined } = await seen()
  expect(outlined).toBe(true) // outlined for a moment
  expect(new Set(tops).size).toBe(1) // landed once: never moved
})

test('on a phone, scrolling up reads the earlier messages, up to the first, without moving what is read', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 780 }, hasTouch: true, isMobile: true })
  const page = await context.newPage()
  await openDemo(page, `?long=1000&paged#/d/demo/s/plan-launch`)
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log.locator('[data-seq="1000"]')).toBeVisible()
  await expect(log.locator('[data-seq="1"]')).toHaveCount(0)

  // Two screens below the first item shown: nothing is read yet.
  await page.waitForTimeout(500)
  const height = await log.evaluate((el) => el.scrollHeight)
  await log.evaluate((el) => (el.scrollTop = el.clientHeight * 2))
  const before = await measuredPosition(log)
  expect(await log.evaluate((el) => el.scrollHeight)).toBeLessThan(height * 1.5)
  // Up to within a screen of it.
  const moved = await log.evaluate((el) => {
    const by = el.scrollTop - el.clientHeight * 0.9
    el.scrollTop -= by
    return by
  })
  await expect.poll(() => log.evaluate((el) => el.scrollHeight)).toBeGreaterThan(height * 1.5)
  // The message read stays where the reader's own scroll put it.
  await expect.poll(async () => Math.abs((await topOf(log, before.seq)) - before.top - moved)).toBeLessThanOrEqual(4)
  await expect(newMessages(page)).toHaveCount(0)

  await expect
    .poll(
      async () => {
        await log.evaluate((el) => (el.scrollTop = 0))
        return log.locator('[data-seq="1"]').count()
      },
      { timeout: 20_000, intervals: [200] },
    )
    .toBe(1)
  await expect(log.locator('[data-seq="1"]')).toBeInViewport()
  await context.close()
})
