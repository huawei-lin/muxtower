// The session header on its grid (components/ui/header-grid.tsx), on the demo's made-up hub: the lead zone
// (only the panel-left, ruled for the header's full height) while the layout hides the list, none while it
// shows; one left edge for the title's two lines; the corner mark on the button's corner; a phone's
// header with a back chevron, the state first in the meta line and nothing wider than the screen; a strip
// under the header on the same grid.
import { expect, test, type Browser, type Page } from '@playwright/test'
import { DEMO } from './demo'
import { expectWhole } from './text'

async function start(browser: Browser, width: number, height: number, touch = false, query = '', id = 'web-app') {
  const page = await (await browser.newContext({ viewport: { width, height }, hasTouch: touch, isMobile: touch })).newPage()
  await page.goto(`${DEMO}${query}#/d/demo/s/${id}`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 })
  return page
}

const header = (page: Page) => page.locator('header[data-component="session header"]')
const zone = (page: Page) => header(page).locator('[data-component="lead zone"]')
const box = async (l: ReturnType<Page['locator']>) => (await l.boundingBox())!

test('desktop 1280, session only: the panel-left alone in a ruled lead zone, the title lines on one edge', async ({ browser }) => {
  const page = await start(browser, 1280, 800)
  await page.getByRole('radio', { name: 'Session only', exact: true }).click()
  await expect(zone(page)).toBeVisible()
  const [h, z] = [await box(header(page)), await box(zone(page))]
  expect(Math.round(z.width)).toBe(52)
  expect(Math.round(z.height)).toBe(Math.round(h.height - 1)) // the header's full height, its bottom rule aside
  await expect(zone(page)).toHaveCSS('border-right-width', '1px')
  await expect(zone(page).getByRole('button')).toHaveCount(1)
  const toggle = zone(page).getByRole('button', { name: /^Show sessions/ })
  await expect(toggle).toBeVisible()
  // The count on the button's top-right corner, ringed: its own, not the title's.
  const badge = toggle.locator('[data-component="corner mark"]')
  const name = await toggle.getAttribute('aria-label')
  const needs = /\((\d+) needs? you\)/.exec(name ?? '')?.[1]
  if (needs) {
    await expect(badge).toHaveText(needs)
    const [b, t] = [await box(badge), await box(toggle)]
    expect(b.x + b.width).toBeLessThanOrEqual(t.x + t.width + 1)
    expect(b.y).toBeLessThanOrEqual(t.y + 1)
    expect(b.x).toBeGreaterThan(t.x + t.width / 2)
  }
  // One left edge: the name and the meta line, past the rule.
  const [title, meta] = [
    await box(header(page).getByRole('heading', { level: 1 })),
    await box(header(page).locator('[data-component="session meta"]')),
  ]
  expect(Math.round(title.x)).toBe(Math.round(meta.x))
  expect(title.x - (z.x + z.width)).toBeLessThanOrEqual(13)
  // The meta line is text parted by "·", the project after its hue's dot.
  await expect(header(page).locator('[data-component="session meta"] [data-separator]')).toHaveCount(2)
  await expect(header(page).locator('[data-tag="project"] > span[aria-hidden][data-hue]')).toHaveCount(1)
})

test('desktop 1280, the panes shown: no lead zone, the title at the header’s padding', async ({ browser }) => {
  const page = await start(browser, 1280, 800)
  await expect(page.getByRole('complementary', { name: 'Navigation' })).toBeVisible()
  await expect(zone(page)).toHaveCount(0)
  const [h, title] = [await box(header(page)), await box(header(page).getByRole('heading', { level: 1 }))]
  expect(Math.round(title.x - h.x)).toBe(16)
})

test('phone 390: a back chevron in the zone, the whole state first in the meta line, no machine, 40 px switch and ⋯, no overflow', async ({
  browser,
}) => {
  const page = await start(browser, 390, 844, true)
  const z = await box(zone(page))
  expect(Math.round(z.width)).toBe(48)
  const back = zone(page).getByRole('button', { name: /^Show sessions/ })
  const b = await box(back)
  expect(b.width).toBeGreaterThanOrEqual(40)
  expect(b.height).toBeGreaterThanOrEqual(40)
  // The state as a word at the meta line's start, not a badge beside the name.
  const meta = header(page).locator('[data-component="session meta"]')
  await expect(meta).toContainText(/^Has a question/)
  // The view switch and the menu fit; read aloud is not in the header.
  await expect(header(page).getByRole('button', { name: 'More actions' })).toBeInViewport({ ratio: 1 })
  await expect(header(page).getByRole('radiogroup', { name: 'Show' })).toBeInViewport({ ratio: 1 })
  await expect(header(page).getByRole('button', { name: /Read the last reply aloud|Stop reading/ })).toHaveCount(0)
  // Both 40 px touch targets on a phone (the view switch's segments and ⋯).
  for (const target of [header(page).getByRole('button', { name: 'More actions' }), ...(await header(page).getByRole('radio').all())]) {
    const [t, name] = [await box(target), (await target.getAttribute('aria-label')) ?? (await target.getAttribute('title'))]
    expect(t.width, `${name}: width`).toBeGreaterThanOrEqual(40)
    expect(t.height, `${name}: height`).toBeGreaterThanOrEqual(40)
  }
  // The long state is whole (never cut); the machine is left out of the line (the ⓘ still says it).
  const state = meta.getByText('Has a question', { exact: true })
  await expectWhole(state)
  await expect(meta.locator('[data-tag="machine"]')).toHaveCount(0)
  // Every item there shows, each cut with its ellipsis: none is clipped off the line's end.
  const [project, items] = [await box(meta.locator('[data-tag="project"]')), await box(meta.locator('[data-tag]').first().locator('..'))]
  expect(project.x + project.width).toBeLessThanOrEqual(items.x + items.width + 1)
  // Nothing wider than the screen: the page, the header, and the meta line (cut, never wrapped).
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  const h = await header(page).evaluate((el) => ({ scroll: el.scrollWidth, client: el.clientWidth }))
  expect(h.scroll).toBeLessThanOrEqual(h.client)
  expect((await box(meta)).height).toBeLessThan(30) // one line (the ⓘ, 24 px, sets its height)
  expect((await box(header(page))).x + (await box(header(page))).width).toBeLessThanOrEqual(390)
})

// A strip under the header (the demo's `?fullscreen=`: earlier output is in the conversation) on the header's
// grid: its icon centred where the toggle is, its text on the title's edge; with the panes shown, at the
// header's padding like the title.
for (const [width, height, touch] of [
  [1280, 800, false],
  [390, 844, true],
] as const) {
  test(`${width}: a strip's icon centred on the lead zone, its text on the title's edge`, async ({ browser }) => {
    const page = await start(browser, width, height, touch, '?fullscreen=web-app')
    if (width > 400) await page.getByRole('radio', { name: 'Session only', exact: true }).click()
    const strip = page.getByRole('button', { name: /^Full-screen app: earlier output/ })
    await expect(strip).toBeVisible()
    await expect(zone(page)).toBeVisible()
    const [z, icon, text, title] = [
      await box(zone(page)),
      await box(strip.locator('svg')),
      await box(strip.getByText(/^Full-screen app/)),
      await box(header(page).getByRole('heading', { level: 1 })),
    ]
    expect(Math.abs(icon.x + icon.width / 2 - (z.x + z.width / 2))).toBeLessThanOrEqual(1)
    // Where its text starts: the span's box plus its own left padding (the inset past the zone).
    const inset = await strip.getByText(/^Full-screen app/).evaluate((el) => parseFloat(getComputedStyle(el).paddingLeft))
    expect(Math.abs(text.x + inset - title.x)).toBeLessThanOrEqual(1)
  })
}

test('1280, the panes shown: no zone, a strip’s icon at the header’s padding, where the title starts', async ({ browser }) => {
  const page = await start(browser, 1280, 800, false, '?fullscreen=web-app')
  await expect(zone(page)).toHaveCount(0)
  const strip = page.getByRole('button', { name: /^Full-screen app: earlier output/ })
  const [icon, title] = [await box(strip.locator('svg')), await box(header(page).getByRole('heading', { level: 1 }))]
  expect(Math.abs(icon.x - title.x)).toBeLessThanOrEqual(1)
})

/** The header's controls (its title's ⓘ aside: 24 px), by name. */
async function controls(page: Page) {
  const found = [
    ...(await header(page).getByRole('radio').all()),
    ...(await header(page)
      .getByRole('button', { name: /^(Show sessions|Read the last reply aloud|More actions)/ })
      .all()),
  ]
  return Promise.all(
    found.map(async (l) => ({ name: (await l.getAttribute('aria-label')) ?? (await l.getAttribute('title')), ...(await box(l)) })),
  )
}

// Their size follows the pointer, not the width: an unfolded foldable (the list beside the session, or not).
for (const only of [false, true]) {
  test(`touch 880${only ? ', session only' : ''}: the header's controls are 40 px, apart, nothing overflows`, async ({ browser }) => {
    const page = await start(browser, 880, 844, true, '', 'bill-lead') // it has a reply to read aloud
    if (only) {
      // The switch is the sidebar's: in the drawer the list's panel-left opens.
      await page.getByRole('button', { name: /^Show the sidebar/ }).click()
      await page.getByRole('radio', { name: 'Session only', exact: true }).click()
      await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)
    }
    await expect(zone(page)).toHaveCount(only ? 1 : 0)
    const all = await controls(page)
    expect(all.length).toBeGreaterThanOrEqual(only ? 5 : 4) // the switch's two, read aloud, ⋯ (and the toggle)
    for (const c of all) expect(Math.min(c.width, c.height), `${c.name}`).toBeGreaterThanOrEqual(40)
    for (const [i, a] of all.entries())
      for (const b of all.slice(i + 1))
        expect(a.x + a.width <= b.x + 0.5 || b.x + b.width <= a.x + 0.5, `${a.name} and ${b.name} apart`).toBe(true)
    expect(await header(page).evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(880)
  })
}

test('mouse: the view switch and ⋯ are 32 px high at 390 as at 1280', async ({ browser }) => {
  for (const width of [1280, 390]) {
    const page = await start(browser, width, 844)
    const sized = (await controls(page)).filter((c) => !c.name?.startsWith('Show sessions')) // 40 px everywhere
    expect(sized.length).toBeGreaterThanOrEqual(3)
    for (const c of sized) expect(Math.round(c.height), `${width}: ${c.name}`).toBe(32)
  }
})
