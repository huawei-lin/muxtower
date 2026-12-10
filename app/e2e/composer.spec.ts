// The composer's geometry, on the demo: one rounded box holds the text and, at its bottom, a toolbar whose
// controls are all one height (40 px for a finger, 34 with a mouse: `ComposerToolbar`, by ControlSize), with
// nothing of the composer outside the box. `?clip` turns on the demo's voice (dictate, Live, its chip, driven
// by `muxtowerClip.live`), `?queued=<id>` a message waiting in the agent's queue (the Send now chip).
import { expect, test, type Browser, type Page } from '@playwright/test'
import { DEMO } from './demo'

async function open(browser: Browser, width: number, touch: boolean, { live = true, queued = true } = {}) {
  const context = await browser.newContext({ viewport: { width, height: 844 }, hasTouch: touch, isMobile: touch })
  const page = await context.newPage()
  const query = ['clip', queued ? 'queued=web-app' : ''].filter(Boolean).join('&')
  await page.goto(`${DEMO}?${query}#/d/demo/s/web-app`)
  expect(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)).toBe(touch)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 })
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
  if (queued) await expect(toolbar(page).getByRole('button', { name: /^Send now/ })).toBeVisible({ timeout: 15_000 })
  return page
}

const composer = (page: Page) => page.locator('[data-component="composer"]')
const toolbar = (page: Page) => page.locator('[data-component="composer toolbar"]')

/** Every control of the toolbar (buttons, chips, the buttons inside a chip): its height and box. */
async function controls(page: Page) {
  return toolbar(page).evaluate((bar) =>
    [...bar.querySelectorAll<HTMLElement>('[data-toolbar-control], [data-toolbar-control] button')]
      .filter((el) => el.getClientRects().length)
      .map((el) => {
        const r = el.getBoundingClientRect()
        return {
          name: el.getAttribute('aria-label') ?? el.textContent?.trim() ?? el.tagName,
          top: r.top,
          bottom: r.bottom,
          left: r.left,
          right: r.right,
          height: r.height,
        }
      }),
  )
}

for (const [label, width, touch, height] of [
  ['touch 390', 390, true, 40],
  ['touch 880 (an unfolded foldable)', 880, true, 40],
  ['mouse 1440', 1440, false, 34],
  ['mouse 390', 390, false, 34],
] as const) {
  test(`${label}: every toolbar control is ${height} px, all inside the one box`, async ({ browser }) => {
    const page = await open(browser, width, touch)
    const all = await controls(page)
    const names = all.map((c) => c.name)
    for (const name of [/^Show keys/, /^Add photos$/, /^Live: writing/, /^Read aloud/, /^Stop writing/, /^Send now/, /^Speak$/, /^Send$/])
      expect(
        names.some((n) => name.test(n)),
        `${name} in ${names.join(', ')}`,
      ).toBe(true)
    for (const c of all) expect(c.height, c.name).toBeCloseTo(height, 0)
    // Nothing of the composer outside its box: the toolbar, the text, and no control of the footer beside it.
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
    // The same padding on every side: the toolbar's controls sit as far from the box's bottom as the text from its top.
    const text = (await page.getByPlaceholder('Message the agent').boundingBox())!
    const bar = (await toolbar(page).boundingBox())!
    expect(Math.abs(text.x - box.x - (box.x + box.width - (bar.x + bar.width)))).toBeLessThanOrEqual(1)
    expect(Math.abs(text.y - box.y - (box.y + box.height - (bar.y + bar.height)))).toBeLessThanOrEqual(1)
  })
}

test('touch 880: photos are one tap in the toolbar; camera and file are in the + panel, under the keys', async ({ browser }) => {
  const page = await open(browser, 880, true, { live: false, queued: false })
  const chooser = page.waitForEvent('filechooser')
  await toolbar(page).getByRole('button', { name: 'Add photos' }).click()
  const picker = await chooser
  expect(await picker.element().getAttribute('accept')).toBe('image/*')
  expect(await picker.element().getAttribute('capture')).toBeNull() // the library, not the camera
  await expect(page.getByRole('button', { name: /paperclip|Add pictures or files/ })).toHaveCount(0)
  await toolbar(page).getByRole('button', { name: 'Show keys, camera and files' }).click()
  const keys = page.getByRole('toolbar', { name: 'Keys' })
  await expect(keys.getByRole('button', { name: 'Escape' })).toBeVisible()
  for (const name of ['Camera', 'File']) await expect(page.getByRole('button', { name, exact: true })).toBeVisible()
  const [pad, camera] = [(await keys.boundingBox())!, (await page.getByRole('button', { name: 'Camera', exact: true }).boundingBox())!]
  expect(camera.y).toBeGreaterThanOrEqual(pad.y + pad.height - 0.5) // under the key pad
  const cameraPicker = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: 'Camera', exact: true }).click()
  expect(await (await cameraPicker).element().getAttribute('capture')).toBe('environment')
})

test('the box grows upward with the text; the toolbar stays at its bottom', async ({ browser }) => {
  const page = await open(browser, 390, true, { live: false, queued: false })
  const [box, bar] = [(await composer(page).boundingBox())!, (await toolbar(page).boundingBox())!]
  await page.getByPlaceholder('Message the agent').fill(Array.from({ length: 6 }, (_, i) => `Line ${i + 1} of a long message`).join('\n'))
  await expect.poll(async () => (await composer(page).boundingBox())!.height).toBeGreaterThan(box.height + 80)
  const [grown, barNow] = [(await composer(page).boundingBox())!, (await toolbar(page).boundingBox())!]
  expect(grown.y + grown.height).toBeCloseTo(box.y + box.height, 0) // its bottom stays: it grew upward
  expect(barNow.y).toBeCloseTo(bar.y, 0) // the toolbar did not move
  const text = (await page.getByPlaceholder('Message the agent').boundingBox())!
  expect(text.y + text.height).toBeLessThanOrEqual(barNow.y)
})

test('360 px with Live and Send now: nothing overflows', async ({ browser }) => {
  const page = await open(browser, 360, true)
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
