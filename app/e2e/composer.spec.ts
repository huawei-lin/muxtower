// The composer's geometry, on the demo: one rounded box holding everything, its controls all one height (40 px
// for a finger, 34 with a mouse: by ControlSize), nothing of the composer outside it. One row (the controls
// either side of the text) while the text takes a line and no chip shows; two (the text on top, the toolbar
// under it) once the text needs more or a chip shows. `?clip` turns on the demo's voice (dictate, Live and its
// chip, driven by `muxtowerClip.live`), `?queued=<id>` a message waiting in the agent's queue (Send now).
import { expect, test, type Browser, type Page } from '@playwright/test'
import { DEMO } from './demo'
import { settled } from './settled'

async function open(browser: Browser, width: number, touch: boolean, { live = true, queued = true, height = 844 } = {}) {
  const context = await browser.newContext({ viewport: { width, height }, hasTouch: touch, isMobile: touch })
  const page = await context.newPage()
  const query = ['clip', queued ? 'queued=web-app' : ''].filter(Boolean).join('&')
  await page.goto(`${DEMO}?${query}#/d/demo/s/web-app`)
  expect(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)).toBe(touch)
  await expect(text(page)).toBeVisible({ timeout: 20_000 })
  if (live) {
    await page.evaluate(() =>
      (window as unknown as { muxtowerClip: { live: (s: object) => void } }).muxtowerClip.live({
        phase: 'listening',
        commands: { state: 'ready' },
      }),
    )
    await expect(page.locator('[data-component="live chip"]')).toBeVisible()
    // Its first-use tip, once: out of the way.
    const gotIt = page.getByRole('button', { name: 'Got it' })
    while (await gotIt.count()) await gotIt.first().click()
  }
  if (queued) await expect(composer(page).getByRole('button', { name: 'Send now', exact: true })).toBeVisible({ timeout: 15_000 })
  await settled(page) // its controls their own size: none still coming or going
  return page
}

const composer = (page: Page) => page.locator('[data-component="composer"]')
const text = (page: Page) => page.getByPlaceholder('Message the agent')
const rows = (page: Page) => composer(page).getAttribute('data-rows')

/** Every control of the composer (buttons, chips, the buttons inside a chip): its height and box. */
async function controls(page: Page) {
  return composer(page).evaluate((form) =>
    [...form.querySelectorAll<HTMLElement>('[data-toolbar-control], [data-toolbar-control] button')]
      .filter((el) => el.getClientRects().length)
      .map((el) => {
        const r = el.getBoundingClientRect()
        const name = el.getAttribute('aria-label') ?? el.textContent?.trim() ?? el.tagName
        return { name, top: r.top, bottom: r.bottom, left: r.left, right: r.right, height: r.height }
      }),
  )
}

/** The same height for every control, all inside the box, none of the footer's beside it, the same padding
 *  on every side. */
async function expectGeometry(page: Page, height: number, names: RegExp[]) {
  const all = await controls(page)
  const found = all.map((c) => c.name)
  for (const name of names)
    expect(
      found.some((n) => name.test(n)),
      `${name} in ${found.join(', ')}`,
    ).toBe(true)
  for (const c of all) expect(c.height, c.name).toBeCloseTo(height, 0)
  const box = (await composer(page).boundingBox())!
  for (const c of all) {
    expect(c.left, c.name).toBeGreaterThanOrEqual(box.x)
    expect(c.right, c.name).toBeLessThanOrEqual(box.x + box.width)
    expect(c.top, c.name).toBeGreaterThanOrEqual(box.y)
    expect(c.bottom, c.name).toBeLessThanOrEqual(box.y + box.height)
  }
  const outside = await page.locator('footer').evaluate((footer, b) => {
    const form = footer.querySelector('[data-component="composer"]')!
    return [...footer.querySelectorAll('button, textarea')]
      .filter((el) => el.getClientRects().length && !form.contains(el))
      .filter((el) => {
        const r = el.getBoundingClientRect()
        return r.bottom > b.y && r.top < b.y + b.height // beside the box, left or right of it
      })
      .map((el) => el.getAttribute('aria-label') ?? el.textContent)
  }, box)
  expect(outside).toEqual([])
  // The same padding on every side: what is nearest each edge of the box is as far from it as the others.
  const t = (await text(page).boundingBox())!
  const inner = [...all, { left: t.x, right: t.x + t.width, top: t.y, bottom: t.y + t.height }]
  const gaps = [
    Math.min(...inner.map((r) => r.left)) - box.x,
    box.x + box.width - Math.max(...inner.map((r) => r.right)),
    Math.min(...inner.map((r) => r.top)) - box.y,
    box.y + box.height - Math.max(...inner.map((r) => r.bottom)),
  ]
  for (const gap of gaps) expect(Math.abs(gap - gaps[0]!)).toBeLessThanOrEqual(1)
}

for (const [label, width, touch, height] of [
  ['touch 390', 390, true, 40],
  ['touch 880 (an unfolded foldable)', 880, true, 40],
  ['mouse 1440', 1440, false, 34],
  ['mouse 390', 390, false, 34],
] as const) {
  test(`${label}, one row: the text and every control ${height} px, all inside the one box`, async ({ browser }) => {
    const page = await open(browser, width, touch, { live: false, queued: false })
    expect(await rows(page)).toBe('one')
    await expectGeometry(page, height, [/^Show keys/, /^Add photos$/, /^Speak$/, /^Turn Live on$/, /^Send$/])
    expect((await text(page).boundingBox())!.height).toBeCloseTo(height, 0) // the text's row is the controls'
  })

  test(`${label}, two rows (Live, Send now): every control ${height} px, all inside the one box`, async ({ browser }) => {
    const page = await open(browser, width, touch)
    expect(await rows(page)).toBe('two') // a chip shows
    await expectGeometry(page, height, [
      /^Show keys/,
      /^Add photos$/,
      /^Live: writing/,
      /^Read aloud/,
      /^Stop writing/,
      /^Send now$/,
      /^Speak$/,
      /^Send$/,
    ])
    const send = composer(page).getByRole('button', { name: 'Send', exact: true })
    const [t, bar] = [(await text(page).boundingBox())!, (await send.boundingBox())!]
    expect(t.y + t.height).toBeLessThanOrEqual(bar.y) // the text on top, the toolbar under it
  })
}

test('360×520, keyboard up, a question card: one row while empty, the conversation keeps room', async ({ browser }) => {
  const page = await open(browser, 360, true, { live: false, queued: false, height: 520 })
  await page.getByRole('radio', { name: 'Conversation' }).click()
  await text(page).focus() // the keyboard up: focus alone does not make it two rows
  expect(await rows(page)).toBe('one')
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log).toBeVisible()
  // A later change to the composer cannot squeeze the conversation away unnoticed.
  expect((await log.boundingBox())!.height).toBeGreaterThanOrEqual(96)
})

test('360×520, keyboard up, a message typed but not sent: its banner just over the box, the conversation keeps room', async ({
  browser,
}) => {
  const context = await browser.newContext({ viewport: { width: 360, height: 520 }, hasTouch: true, isMobile: true })
  const page = await context.newPage()
  await page.goto(`${DEMO}#/d/demo/s/tidy-up`)
  await expect(text(page)).toBeVisible({ timeout: 20_000 })
  await page.getByRole('radio', { name: 'Conversation' }).click()
  await text(page).focus()
  expect(await rows(page)).toBe('one')
  const banner = page.locator('[data-unsent]')
  await expect(banner).toContainText('Typed but not sent')
  await settled(page)
  const [b, box] = [(await banner.boundingBox())!, (await composer(page).boundingBox())!]
  expect(b.y + b.height).toBeLessThanOrEqual(box.y) // over the box, in its slot
  expect(box.y - (b.y + b.height)).toBeLessThan(16) // nothing between them
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log).toBeVisible()
  expect((await log.boundingBox())!.height).toBeGreaterThanOrEqual(96)
})

test('typing past a line turns it into two rows: the same field, the caret where it was', async ({ browser }) => {
  const page = await open(browser, 390, true, { live: false, queued: false })
  const field = text(page)
  await field.evaluate((el) => (el.dataset.same = ''))
  await field.focus()
  await page.keyboard.type('Check the notes')
  expect(await rows(page)).toBe('one')
  await page.keyboard.type(' and the changelog before tagging the release')
  await expect.poll(() => rows(page)).toBe('two')
  const kept = await field.evaluate((el: HTMLTextAreaElement) => [
    el.dataset.same,
    el.selectionStart === el.value.length,
    document.activeElement === el,
  ])
  expect(kept).toEqual(['', true, true])
  await page.keyboard.type('!') // the caret still at the end: typing goes on where it was
  await expect(field).toHaveValue(/release!$/)
  await field.fill('')
  await expect.poll(() => rows(page)).toBe('one')
})

test('sending a line that took two rows: back to one, the conversation still at its very end', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })
  const page = await context.newPage()
  await page.goto(`${DEMO}?fail=input#/d/demo/s/web-app`) // the message stays, said not sent: nothing else comes
  await expect(text(page)).toBeVisible({ timeout: 20_000 })
  await page.getByRole('radio', { name: 'Conversation' }).click()
  const log = page.getByRole('log', { name: 'Conversation' })
  const views = page.getByRole('region', { name: 'Session views' })
  await expect
    .poll(async () => {
      const [c, p] = await Promise.all([log.boundingBox(), views.boundingBox()])
      return c && p ? Math.abs(c.x - p.x) : Infinity
    })
    .toBeLessThan(0.5)
  await text(page).fill('Also add a legend to the chart')
  await expect.poll(() => rows(page)).toBe('two')
  await composer(page).getByRole('button', { name: 'Send', exact: true }).click()
  await expect(page.locator('[data-outgoing="failed"]')).toBeVisible({ timeout: 15_000 })
  await expect.poll(() => rows(page)).toBe('one')
  // The new row and the box shrinking each followed: not a pixel short of the end.
  await expect.poll(() => log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeLessThanOrEqual(1)
})

test('two rows: the box grows upward with the text; the toolbar stays at its bottom', async ({ browser }) => {
  const page = await open(browser, 390, true, { live: true, queued: false })
  expect(await rows(page)).toBe('two')
  const send = composer(page).getByRole('button', { name: 'Send', exact: true })
  const [box, bar] = [(await composer(page).boundingBox())!, (await send.boundingBox())!]
  await text(page).fill(Array.from({ length: 6 }, (_, i) => `Line ${i + 1} of a long message`).join('\n'))
  await expect.poll(async () => (await composer(page).boundingBox())!.height).toBeGreaterThan(box.height + 80)
  await settled(page)
  const [grown, barNow] = [(await composer(page).boundingBox())!, (await send.boundingBox())!]
  expect(grown.y + grown.height).toBeCloseTo(box.y + box.height, 0) // its bottom stays: it grew upward
  expect(barNow.y).toBeCloseTo(bar.y, 0) // the toolbar did not move
  const t = (await text(page).boundingBox())!
  expect(t.y + t.height).toBeLessThanOrEqual(barNow.y)
})

test('touch 880: photos are one tap in the toolbar; camera and file are in the + panel, under the keys', async ({ browser }) => {
  const page = await open(browser, 880, true, { live: false, queued: false })
  const chooser = page.waitForEvent('filechooser')
  await composer(page).getByRole('button', { name: 'Add photos' }).click()
  const picker = await chooser
  expect(await picker.element().getAttribute('accept')).toBe('image/*')
  expect(await picker.element().getAttribute('capture')).toBeNull() // the library, not the camera
  await expect(page.getByRole('button', { name: /paperclip|Add pictures or files/ })).toHaveCount(0)
  await composer(page).getByRole('button', { name: 'Show keys, camera and files' }).click()
  const keys = page.getByRole('toolbar', { name: 'Keys' })
  await expect(keys.getByRole('button', { name: 'Escape' })).toBeVisible()
  for (const name of ['Camera', 'File']) await expect(page.getByRole('button', { name, exact: true })).toBeVisible()
  // Both read in one frame: the panel is still opening, and moves them together.
  const [padBottom, cameraTop] = await keys.evaluate((pad) => {
    const camera = [...document.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Camera')!
    return [pad.getBoundingClientRect().bottom, camera.getBoundingClientRect().top]
  })
  expect(cameraTop).toBeGreaterThanOrEqual(padBottom - 0.5) // under the key pad
  const cameraPicker = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: 'Camera', exact: true }).click()
  expect(await (await cameraPicker).element().getAttribute('capture')).toBe('environment')
})

for (const [label, options] of [
  ['one row', { live: false, queued: false }],
  ['two rows, Live and Send now', { live: true, queued: true }],
] as const)
  test(`360 px, ${label}: nothing overflows`, async ({ browser }) => {
    const page = await open(browser, 360, true, options)
    const box = (await composer(page).boundingBox())!
    for (const c of await controls(page)) expect(c.right, c.name).toBeLessThanOrEqual(box.x + box.width + 0.5)
    const overflow = await page
      .locator('footer')
      .evaluate((footer) =>
        [footer, ...footer.querySelectorAll<HTMLElement>('*')]
          .filter((el) => el.getClientRects().length && el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflowX !== 'hidden')
          .map((el) => el.getAttribute('data-component') ?? el.tagName),
      )
    expect(overflow).toEqual([])
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  })

// Live paused (commands only): the whole label where the pill has room for it; its first word where it would be
// cut; none where even that would be (the ear and the chip's name say it then). Never an ellipsis. Measured in the
// page, never by a width breakpoint: a finger's 40 px controls leave less room than a mouse's 34 px ones.
for (const [width, touch, words] of [
  [1280, false, 'Commands only'],
  [390, false, 'Commands'],
  [390, true, ''],
] as const)
  test(`${width} px ${touch ? 'touch' : 'mouse'}, Live paused: the label reads "${words}", whole`, async ({ browser }) => {
    const page = await open(browser, width, touch, { queued: false })
    await page.evaluate(() => (window as unknown as { muxtowerClip: { live: (s: object) => void } }).muxtowerClip.live({ phase: 'paused' }))
    await settled(page)
    const label = page.locator('[data-component="live chip"] [data-words]')
    await expect(label).toHaveText(words)
    await expect.poll(() => label.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true) // not cut
  })
