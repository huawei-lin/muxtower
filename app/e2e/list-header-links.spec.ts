// The list header's first row, on the demo's made-up hub: where the sidebar is not docked (a phone, a tablet)
// the panel-left, the title, then Inbox and Daemons one tap away, List options and New session, every icon
// control one size (the pointer's), one gap apart, the Inbox with no count; docked, the sidebar has the links
// and the header does not. At 360 px the header still fits, only a long title cut.
import { expect, test, type Browser, type Locator, type Page } from '@playwright/test'
import { DEMO } from './demo'
import { settled } from './settled'
import { expectWhole } from './text'

async function start(browser: Browser, width: number, height: number, touch = false, path = '#/') {
  const context = await browser.newContext({ viewport: { width, height }, hasTouch: touch, isMobile: touch })
  const page = await context.newPage()
  await page.goto(`${DEMO}${path}`)
  await expect(page.getByPlaceholder('Search sessions').first()).toBeVisible({ timeout: 20_000 }) // a cold dev server's first page
  return page
}

const header = (page: Page) => page.locator('[data-component="session list"]').first().locator('> :first-child')
const inbox = (page: Page) => header(page).getByRole('link', { name: /^Inbox/ })
const daemons = (page: Page) => header(page).getByRole('link', { name: /^Daemons/ })

/** The header's first row: its icon controls (`HeaderButton`), left to right. */
const controls = (page: Page) => header(page).locator('> :first-child [data-header-control]')

for (const width of [360, 390, 430]) {
  test(`phone ${width}: one row of equal 40 px icon controls, equal gaps, "All sessions" and its count in full`, async ({ browser }) => {
    const page = await start(browser, width, 800, true)
    await settled(page)
    const names = await controls(page).evaluateAll((els) => els.map((el) => el.getAttribute('aria-label')))
    expect(names.map((n) => n?.replace(/ \(.*\)$/, ''))).toEqual(['Show the sidebar', 'Inbox', 'Daemons', 'List options', 'New session'])
    await expect(header(page).getByRole('radiogroup', { name: 'Layout' })).toHaveCount(0) // the switch is the sidebar's
    const boxes = await controls(page).evaluateAll((els) =>
      els.map((el) => {
        const r = el.getBoundingClientRect()
        const glyph = el.querySelector('svg')!.getBoundingClientRect()
        return { x: r.x, y: r.y, w: r.width, h: r.height, glyph: [glyph.width, glyph.height] }
      }),
    )
    for (const b of boxes) {
      expect(b.w).toBe(40)
      expect(b.h).toBe(40)
      expect(b.glyph).toEqual([20, 20])
      expect(b.y).toBe(boxes[0].y) // one row
      expect(b.x).toBeGreaterThanOrEqual(0)
      expect(b.x + b.w).toBeLessThanOrEqual(width)
    }
    // The actions (all but the panel-left, which the title follows) one gap apart.
    const gaps = boxes.slice(2).map((b, i) => Math.round((b.x - (boxes[i + 1].x + boxes[i + 1].w)) * 10) / 10)
    expect(new Set(gaps).size).toBe(1)
    // The title and the count in full, between the panel-left and the Inbox.
    const h1 = header(page).getByRole('heading', { level: 1 })
    await expect(h1).toHaveText('All sessions')
    await expectWhole(h1)
    const subtitle = h1.locator('xpath=../following-sibling::div[1]')
    await expect(subtitle).toHaveText(/^\d+ sessions?$/)
    await expectWhole(subtitle)
    const title = (await h1.boundingBox())!
    expect(title.x).toBeGreaterThanOrEqual(boxes[0].x + boxes[0].w)
    expect(title.x + title.width).toBeLessThanOrEqual(boxes[1].x)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  })
}

test('mouse 600: the same row at 32 px, a 16 px glyph', async ({ browser }) => {
  const page = await start(browser, 600, 800)
  await settled(page)
  const boxes = await controls(page).evaluateAll((els) =>
    els.map((el) => [
      el.getBoundingClientRect().width,
      el.getBoundingClientRect().height,
      el.querySelector('svg')!.getBoundingClientRect().width,
    ]),
  )
  expect(boxes).toHaveLength(5)
  for (const b of boxes) expect(b).toEqual([32, 32, 16])
})

test('phone 390: Inbox and Daemons in the list header, the Inbox with no count here or in the sidebar', async ({ browser }) => {
  const page = await start(browser, 390, 844, true)
  await expect(inbox(page)).toBeVisible()
  await expect(daemons(page)).toBeVisible()
  await expect(inbox(page)).toHaveAccessibleName('Inbox') // the demo has open items: still no count
  await expect(inbox(page).locator('[data-component="corner mark"]')).toHaveCount(0)
  await expect(daemons(page)).toHaveAccessibleName('Daemons') // the demo's daemons are well: no dot
  await expect(daemons(page).locator('[data-component="corner mark"]')).toHaveCount(0)

  await page.getByRole('button', { name: /^Show the sidebar/ }).click()
  const entry = page.getByRole('dialog', { name: 'Navigation' }).getByRole('link', { name: /^Inbox/ })
  await expect(entry).toBeInViewport()
  await expect(entry).toHaveText('Inbox')
  await page.keyboard.press('Escape')
  await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)

  await inbox(page).click()
  const sheet = page.getByRole('dialog', { name: 'Inbox' })
  await expect(sheet).toBeVisible()
  await expect(sheet.getByText('Across projects', { exact: true })).toBeVisible() // its own subtitle has no count either
})

test('tablet 900: no layout switch in the list header; the sidebar the panel-left opens has it', async ({ browser }) => {
  const page = await start(browser, 900, 800, true)
  await expect(header(page).getByRole('radiogroup', { name: 'Layout' })).toHaveCount(0)
  await header(page)
    .getByRole('button', { name: /^Show the sidebar/ })
    .click()
  const drawer = page.getByRole('dialog', { name: 'Navigation' })
  await expect(drawer).toBeInViewport()
  const layouts = drawer.getByRole('radiogroup', { name: 'Layout' })
  await expect(layouts).toBeVisible()
  await expect(layouts.getByRole('radio')).toHaveCount(2)
  await expect(layouts.getByRole('radio', { name: 'List and session', exact: true })).toHaveAttribute('aria-checked', 'true')
})

test('phone 390: the links go to the Inbox and the Daemons page', async ({ browser }) => {
  const page = await start(browser, 390, 844, true)
  await expect(inbox(page)).toHaveAttribute('href', /#\/inbox$/)
  await expect(daemons(page)).toHaveAttribute('href', /#\/daemons$/)
  await inbox(page).click()
  await expect(page.getByRole('dialog', { name: 'Inbox' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Inbox' })).toHaveCount(0)
  await daemons(page).click()
  await expect(page.getByRole('heading', { name: 'Daemons', level: 1 })).toBeVisible()
  expect(page.url()).toMatch(/#\/daemons$/)
})

test('tablet 900: the Inbox link is marked while the Inbox is open beside the list', async ({ browser }) => {
  const page = await start(browser, 900, 800, false, '#/inbox')
  await expect(page.locator('[data-component="inbox"]')).toBeVisible()
  await expect(inbox(page)).toHaveAttribute('aria-current', 'page')
  await expect(daemons(page)).not.toHaveAttribute('aria-current', 'page')
})

test('desktop 1440: with the sidebar docked, the header has no Inbox or Daemons link', async ({ browser }) => {
  const page = await start(browser, 1440, 900)
  await expect(page.getByRole('complementary', { name: 'Navigation' })).toBeVisible()
  await expect(header(page).getByRole('button', { name: 'New session' })).toBeVisible()
  await expect(inbox(page)).toHaveCount(0)
  await expect(daemons(page)).toHaveCount(0)
})

test('phone 360: the header fits, nothing overflows, a long title is cut', async ({ browser }) => {
  const folder = `/home/me/${'a-very-long-folder-name-'.repeat(4)}end`
  const page = await start(browser, 360, 800, true, `#/?folder=${encodeURIComponent(folder)}`)
  await expect(inbox(page)).toBeVisible()
  const h1 = header(page).getByRole('heading', { level: 1 })
  await expect(h1).toBeVisible()
  expect(await h1.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true) // cut with an ellipsis, not wrapped
  for (const control of [
    inbox(page),
    daemons(page),
    header(page).getByRole('button', { name: 'New session' }),
    header(page).getByRole('button', { name: /^Show the sidebar/ }),
  ]) {
    const box = (await control.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(360)
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  expect(await header(page).evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
})

/** A corner dot's centre and its glyph's top-right corner, on `control`. */
const dotAndCorner = (control: Locator) =>
  control.evaluate((el) => {
    const dot = el.querySelector('[data-component="corner mark"]')!.getBoundingClientRect()
    const glyph = el.querySelector('svg')!.getBoundingClientRect()
    return { dot: [dot.x + dot.width / 2, dot.y + dot.height / 2], corner: [glyph.right, glyph.top] }
  })

// The dot sits centred on the glyph's top-right corner, on every icon at both sizes (one CornerMark rule),
// within half a pixel (the rule before, 4 px in from the button's corner, was a pixel off either way):
// `?look=update` (a node with an update waiting) gives Daemons its dot; with nothing needing the owner
// (`?clip`, the story held, every session calmed) the panel-left carries the dot too.
for (const [width, touch] of [
  [390, true],
  [1280, false],
] as const) {
  test(`${touch ? 'phone' : 'mouse'} ${width}: the alert dot is centred on the glyph's corner, on Daemons and the panel-left`, async ({
    browser,
  }) => {
    const context = await browser.newContext({ viewport: { width, height: 800 }, hasTouch: touch, isMobile: touch })
    const page = await context.newPage()
    await page.goto(`${DEMO}?look=update&clip#/`)
    await expect(page.getByPlaceholder('Search sessions').first()).toBeVisible({ timeout: 20_000 })
    await page.evaluate(() => {
      const clip = (
        window as unknown as {
          muxtowerClip: {
            hold(): void
            sessions(): { id: string; needs_you?: boolean }[]
            mark(id: string, p: object): void
            remove(id: string): void
          }
        }
      ).muxtowerClip
      clip.hold() // the story's own steps would bring back what needs the owner
      for (const s of clip.sessions()) clip.mark(s.id, { state: 'idle', pending: null }) // needing the owner follows the state
      for (const s of clip.sessions()) if (s.needs_you) clip.remove(s.id) // one that asks otherwise (a trigger's approval)
    })
    // At 1280, the layout that leaves the sidebar out (list and session), so the header has its links.
    if (!touch) await page.getByRole('radio', { name: 'List and session', exact: true }).click()
    const size = touch ? 40 : 32
    await expect(daemons(page)).toHaveAccessibleName(/^Daemons \(.*update is waiting\)$/)
    await expect(daemons(page)).toHaveAttribute('data-badge', 'dot')
    await settled(page)
    expect((await daemons(page).boundingBox())!.width).toBe(size)
    const atDaemons = await dotAndCorner(daemons(page))
    expect(Math.abs(atDaemons.dot[0] - atDaemons.corner[0])).toBeLessThanOrEqual(0.5)
    expect(Math.abs(atDaemons.dot[1] - atDaemons.corner[1])).toBeLessThanOrEqual(0.5)

    // The Daemons page: its panel-left has the dot (no Daemons link beside it there).
    await daemons(page).click()
    await expect(page.getByRole('heading', { name: 'Daemons', level: 1 })).toBeVisible()
    const panelLeft = page.getByRole('button', { name: /^Show the sidebar \(.*update is waiting\)$/ })
    await expect(panelLeft).toHaveAttribute('data-badge', 'dot')
    await settled(page)
    expect((await panelLeft.boundingBox())!.width).toBe(size)
    const { dot, corner } = await dotAndCorner(panelLeft)
    expect(Math.abs(dot[0] - corner[0])).toBeLessThanOrEqual(0.5)
    expect(Math.abs(dot[1] - corner[1])).toBeLessThanOrEqual(0.5)
    await context.close()
  })
}
