// The composer's geometry, on the demo: one rounded box holding everything, its controls all one height (40 px
// for a finger, 34 with a mouse: by ControlSize), nothing of the composer outside it. One row (the controls
// either side of the text) while the text takes a line and no chip shows; two (the text on top, the toolbar
// under it) once the text needs more or a chip shows. `?clip` turns on the demo's voice (dictate, Live and its
// chip, driven by `muxtowerClip.live`), `?queued=<id>` a message waiting in the agent's queue (Send now).
import { expect, test, type Browser, type Page } from '@playwright/test'
import { DEMO } from './demo'
import { holdWebFont } from './fonts'
import { settled } from './settled'
import { expectWhole } from './text'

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

/** Every control of the composer (buttons, chips, the buttons inside a chip): its height and box. A leaving
 *  slot (inert while it eases out) holds no control the owner can use, so it is not one. */
async function controls(page: Page) {
  return composer(page).evaluate((form) =>
    [...form.querySelectorAll<HTMLElement>('[data-toolbar-control], [data-toolbar-control] button')]
      .filter((el) => el.getClientRects().length && !el.closest('[inert]'))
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
// page, never by a width breakpoint: a finger's 40 px controls leave less room than a mouse's 34 px ones. (The
// whole label, at 1280 and 1440: below.)
for (const [width, touch, words] of [
  [390, false, 'Commands'],
  [390, true, ''],
] as const)
  test(`${width} px ${touch ? 'touch' : 'mouse'}, Live paused: the label reads "${words}", whole`, async ({ browser }) => {
    const page = await open(browser, width, touch, { queued: false })
    await page.evaluate(() => (window as unknown as { muxtowerClip: { live: (s: object) => void } }).muxtowerClip.live({ phase: 'paused' }))
    await settled(page)
    const label = page.locator('[data-component="live chip"] [data-words]')
    await expect(label).toHaveText(words)
    await expectWhole(label) // not cut
  })

const liveChip = (page: Page) => page.locator('[data-component="live chip"]')
const liveLabel = (page: Page) => liveChip(page).locator('[data-words]')
const setLive = (page: Page, state: object) =>
  page.evaluate((s) => (window as unknown as { muxtowerClip: { live: (s: object) => void } }).muxtowerClip.live(s), state)
const LIVE_STATES = [
  ['on', { phase: 'listening', commands: { state: 'ready' } }, 'Live'],
  ['paused', { phase: 'paused' }, 'Commands only'],
] as const

// A wide screen has room for the whole label, Live on or paused: never "Li…".
for (const width of [1280, 1440])
  for (const [state, live, words] of LIVE_STATES)
    test(`${width} px mouse, Live ${state}: the label reads "${words}", whole`, async ({ browser }) => {
      const page = await open(browser, width, false, { queued: false })
      await setLive(page, live)
      await settled(page)
      await expect(liveLabel(page)).toHaveText(words)
      await expectWhole(liveLabel(page))
    })

// Its width in fractions of a pixel: the chip is exactly as wide as what it holds, never a whole pixel rounded
// down from it (on a Mac, Inter's "Live" is 27.08 px: a chip of 149 px for 149.08 showed "Li…"). Its words are
// checked by their drawn text's width against the label's (`expectWhole`), since `scrollWidth` and `clientWidth`
// round alike and miss a part of a pixel. The wave is given a margin that puts the chip's natural width a quarter
// pixel past a whole one, whatever the platform's font gives "Live", so this holds on every runner.
test('1440 px mouse, Live on, its natural width a fraction of a pixel: the label reads "Live", whole', async ({ browser }) => {
  const page = await open(browser, 1440, false, { queued: false })
  await setLive(page, LIVE_STATES[0][1])
  await settled(page)
  const natural = await liveChip(page).evaluate((chip) => {
    const inner = chip.firstElementChild as HTMLElement
    inner.style.maxWidth = 'none'
    inner.style.flexShrink = '0'
    const width = parseFloat(getComputedStyle(inner).width)
    inner.style.maxWidth = ''
    inner.style.flexShrink = ''
    return width
  })
  const margin = (1.25 - (natural % 1)) % 1
  await page.addStyleTag({ content: `[data-component="live chip"] .level-wave { margin-inline-end: ${margin}px }` })
  await setLive(page, { phase: 'paused' }) // other words, then back: the chip measured again, with the margin
  await setLive(page, LIVE_STATES[0][1])
  await settled(page)
  await expect(liveLabel(page)).toHaveText('Live')
  await expectWhole(liveLabel(page))
})

// Its room a fraction of a pixel short of "Commands only": the short words, never "Commands on…". The fit is
// decided by unrounded widths with no slack (whole pixels rounded alike, or half a pixel allowed, judged words
// 0.3 px too wide whole). A spacer in the toolbar row takes what leaves the label exactly that much short, on
// every platform's font.
test('1440 px mouse, Live paused, its room 0.3 px short of "Commands only": "Commands", whole', async ({ browser }) => {
  const page = await open(browser, 1440, false, { queued: false })
  await setLive(page, { phase: 'paused' })
  await settled(page)
  await expect(liveLabel(page)).toHaveText('Commands only')
  // The room as the label has it now (its own width and what the row leaves free), against the whole words'.
  const short = await liveChip(page).evaluate((chip) => {
    const width = (el: Element) => parseFloat(getComputedStyle(el).width)
    const row = chip.parentElement!
    const style = getComputedStyle(row)
    const gap = parseFloat(style.columnGap) || 0
    const shown = [...row.children].filter((c) => c.getClientRects().length)
    const inside = width(row) - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)
    const free = inside - shown.reduce((sum, c) => sum + width(c), 0) - gap * (shown.length - 1)
    const label = chip.querySelector('[data-words]')!.parentElement!
    const room = width(label) + Math.max(0, free)
    const whole = width(chip.querySelector('[data-sizer="whole"]')!)
    // A spacer as wide as the room to spare, and 0.3 px more; with its gap.
    const spacer = document.createElement('span')
    spacer.dataset.spacer = ''
    spacer.style.cssText = `flex: none; width: ${room - whole + 0.3 - gap}px`
    row.append(spacer)
    return room - whole + 0.3 - gap
  })
  expect(short).toBeGreaterThan(0) // room to take
  await setLive(page, LIVE_STATES[0][1]) // other words, then back: decided again, with the spacer
  await setLive(page, { phase: 'paused' })
  await settled(page)
  await expect(liveLabel(page)).toHaveText('Commands')
  await expectWhole(liveLabel(page))
})

// The web font late (`holdWebFont`): the chip is first laid out in a fallback much narrower than Inter, then the
// font comes. Its words change width, nothing else does: the chip still ends as wide as they are.
for (const [state, live, words] of LIVE_STATES)
  test(`1440 px mouse, Live ${state}, the web font late: the label ends "${words}", whole`, async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: 1440, height: 844 } })
    const page = await context.newPage()
    const font = await holdWebFont(page)
    await page.goto(`${DEMO}?clip#/d/demo/s/web-app`)
    await expect(text(page)).toBeVisible({ timeout: 20_000 })
    await font.fallback()
    await setLive(page, LIVE_STATES[0][1])
    if (state === 'paused') await setLive(page, live)
    await settled(page)
    await expect(liveLabel(page)).toHaveText(words)
    expect(await font.interIn()).toBe(false) // still the fallback
    const before = await liveChip(page).evaluate((el) => el.offsetWidth)
    await font.release()
    await expect.poll(() => liveChip(page).evaluate((el) => el.offsetWidth)).toBeGreaterThan(before) // Inter: wider
    await settled(page)
    await expect(liveLabel(page)).toHaveText(words)
    await expectWhole(liveLabel(page))
    await context.close()
  })

// Measured while the toolbar's controls are scaled (0.96 while one comes in; 0.5 here, so a sum of drawn widths
// would be plainly wrong): the room is their laid-out widths, so a narrow toolbar still gets the short words, never
// an ellipsis.
test('390 px mouse, Live paused, measured with the chips scaled: "Commands", whole', async ({ browser }) => {
  const page = await open(browser, 390, false, { queued: false })
  await setLive(page, { phase: 'paused' })
  await settled(page)
  await expect(liveLabel(page)).toHaveText('Commands')
  await liveChip(page).evaluate((chip) => {
    for (const el of chip.parentElement!.children as HTMLCollectionOf<HTMLElement>) {
      el.style.transition = 'none'
      el.style.scale = '0.5'
    }
  })
  await page.setViewportSize({ width: 391, height: 844 }) // the row resized: measured again, scaled
  await expect(liveLabel(page)).toHaveText('Commands')
  await expectWhole(liveLabel(page))
})

/** The space between two controls of the composer (by their accessible names; `text` is the message box):
 *  the left edge of the second less the right edge of the first. */
async function space(page: Page, first: string, second: string) {
  const box = async (name: string) =>
    (await (name === 'text' ? text(page) : composer(page).getByRole('button', { name, exact: true })).boundingBox())!
  const [a, b] = [await box(first), await box(second)]
  return b.x - (a.x + a.width)
}

// Toolbar spacing. A ghost icon button is 20 px of icon in a 40 px target, so two side by side with the
// group's gap read further apart than an icon is wide: under a finger, icon buttons next to each other abut
// (an icon run); the gap beside anything else (the text, a chip, Send) stays. With a mouse, the gap everywhere.
const ABUT = 0
const GAP = 4 // gap-1
for (const [label, width, touch, run] of [
  ['touch 390', 390, true, ABUT],
  ['touch 880', 880, true, ABUT],
  ['mouse 1440', 1440, false, GAP],
  ['mouse 390', 390, false, GAP],
] as const) {
  test(`${label}, one row: icon buttons side by side ${run} px apart, the gap beside the text and Send`, async ({ browser }) => {
    const page = await open(browser, width, touch, { live: false, queued: false })
    expect(await rows(page)).toBe('one')
    const keys = (await composer(page)
      .getByRole('button', { name: /^Show keys/ })
      .getAttribute('aria-label'))!
    expect(Math.abs((await space(page, keys, 'Add photos')) - run)).toBeLessThanOrEqual(0.5)
    expect(Math.abs((await space(page, 'Speak', 'Turn Live on')) - run)).toBeLessThanOrEqual(0.5)
    expect(Math.abs((await space(page, 'Turn Live on', 'Send')) - GAP)).toBeLessThanOrEqual(0.5)
    // The text's own spacing, the row's, is the same either side and not the run's.
    const [before, after] = [await space(page, 'Add photos', 'text'), await space(page, 'text', 'Speak')]
    expect(Math.abs(before - after)).toBeLessThanOrEqual(0.5)
    expect(before).toBeGreaterThan(ABUT + 0.5)
  })

  test(`${label}, two rows (Live, Send now): icon buttons ${run} px apart, the gap beside the chips and Send`, async ({ browser }) => {
    const page = await open(browser, width, touch)
    expect(await rows(page)).toBe('two')
    const keys = (await composer(page)
      .getByRole('button', { name: /^Show keys/ })
      .getAttribute('aria-label'))!
    expect(Math.abs((await space(page, keys, 'Add photos')) - run)).toBeLessThanOrEqual(0.5)
    const chip = (await page.locator('[data-component="live chip"]').boundingBox())!
    const photos = (await composer(page).getByRole('button', { name: 'Add photos', exact: true }).boundingBox())!
    expect(Math.abs(chip.x - (photos.x + photos.width) - GAP)).toBeLessThanOrEqual(0.5) // a chip: the gap
    expect(Math.abs((await space(page, 'Speak', 'Send')) - GAP)).toBeLessThanOrEqual(0.5) // Send: the gap
  })
}

// A margin rule sees a sibling that is not displayed, which a gap skips: a control `usePresenceWidth` has hidden
// (`data-gone`; here Live's toggle while Live is on) is passed over. No order of the toolbar puts it in these
// places today, so the page's own controls are moved there.
test('touch 390: a gone control between two others is passed over, as a gap would', async ({ browser }) => {
  const page = await open(browser, 390, true, { queued: false })
  const left = (name: string) =>
    composer(page)
      .getByRole('button', { name, exact: true })
      .evaluate((el) => el.getBoundingClientRect().left)
  const right = (name: string) =>
    composer(page)
      .getByRole('button', { name, exact: true })
      .evaluate((el) => el.getBoundingClientRect().right)
  const keys = (await composer(page)
    .getByRole('button', { name: /^Show keys/ })
    .getAttribute('aria-label'))!
  const move = (where: 'first in its group' | 'after keys' | 'after the chip, Photos after it') =>
    composer(page).evaluate((form, where) => {
      const slot = form.querySelector('[data-gone]')!
      const keys = form.querySelector('[aria-label^="Show keys"]')!
      const photos = form.querySelector('[aria-label="Add photos"]')!
      const chip = form.querySelector('[data-component="live chip"]')!
      if (where === 'first in its group') slot.parentElement!.prepend(slot)
      else if (where === 'after keys') keys.after(slot)
      else chip.after(slot, photos)
    }, where)
  // The slot first in the end group: dictate starts the group, no margin before it.
  await move('first in its group')
  const end = await composer(page)
    .locator('[data-toolbar-group="end"]')
    .evaluate((el) => el.getBoundingClientRect().left)
  expect(Math.abs((await left('Speak')) - end)).toBeLessThanOrEqual(0.5)
  // Between + and Photos: they still abut.
  await move('after keys')
  expect(Math.abs((await left('Add photos')) - (await right(keys)))).toBeLessThanOrEqual(0.5)
  // Between the chip and Photos: the gap, not an icon run.
  await move('after the chip, Photos after it')
  const chip = (await page.locator('[data-component="live chip"]').boundingBox())!
  expect(Math.abs((await left('Add photos')) - (chip.x + chip.width) - GAP)).toBeLessThanOrEqual(0.5)
})
