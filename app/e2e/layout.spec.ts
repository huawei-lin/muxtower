// The layout (sidebar, list and session · list and session · session only), its switch always at the top-left
// of the leftmost pane showing (the sidebar's, the list's or the session's header), the panel-left that opens the one drawer, Alt+F, on the demo's made-up hub.
import { expect, test, type Browser, type Locator, type Page } from '@playwright/test'
import { DEMO } from './demo'

async function start(browser: Browser, width: number, height: number, touch = false) {
  const page = await (await browser.newContext({ viewport: { width, height }, hasTouch: touch })).newPage()
  // A session open (the list leaves only beside one), by its URL: a name like "web-app" matches a project too.
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 }) // a cold dev server's first page
  return page
}

const switchOf = (page: Page) => page.getByRole('radiogroup', { name: 'Layout' })
const segment = (page: Page, name: string) => page.getByRole('radio', { name, exact: true })
const panelLeft = (page: Page, name: 'Show the sidebar' | 'Show sessions') => page.getByRole('button', { name: new RegExp(`^${name}`) })
const drawer = (page: Page) => page.getByRole('dialog', { name: /^(Sessions|Navigation)$/ }).and(page.locator('[aria-modal="true"]'))

/** A layout picked in the switch (docked, or in the drawer, which then closes). */
async function pick(page: Page, layout: string) {
  await segment(page, layout).click()
  await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)
}

/** Alt+F until `shown` is: pressed again only while the layout has not changed. Alt+F toggles, so a press
 *  that landed but showed late must not be repeated (that flipped it back, on and on, on a loaded machine). */
async function altF(page: Page, shown: Locator) {
  await expect(async () => {
    if (!(await shown.isVisible())) await page.keyboard.press('Alt+KeyF')
    await expect(shown).toBeVisible({ timeout: 2000 })
  }).toPass({ timeout: 15_000 })
}

/** The page beside the docked sidebar: no blank column left by a drawer that pushed it aside. */
async function noBlankColumn(page: Page, width: number) {
  await page.getByPlaceholder('Search sessions').first().fill('zzqqxx-nothing')
  await expect(page.getByText(/No sessions match/)).toBeVisible()
  const nav = await page.getByRole('complementary', { name: 'Navigation' }).boundingBox()
  const content = page.locator('main').locator('..')
  await expect(content).toHaveAttribute('style', /^(?!.*translate)/)
  const box = (await content.boundingBox())!
  expect(Math.round(box.x)).toBe(Math.round(nav!.x + nav!.width)) // right beside the sidebar: no gap
  expect(Math.round(box.x + box.width)).toBe(width) // and to the window's edge
}

// The sidebar's drawer pushes the page aside (an inline transform). Gone while open (the sidebar docked
// again: a wider layout picked, Alt+F, the window widened), it must put the page back.
const ways: Record<string, (page: Page) => Promise<void>> = {
  'the full layout picked in the drawer': async (page) => {
    await pick(page, 'List and session')
    await panelLeft(page, 'Show the sidebar').click()
    await expect(drawer(page)).toBeInViewport()
    await pick(page, 'Sidebar, list and session')
  },
  'Alt+F there and back with the drawer open': async (page) => {
    await pick(page, 'List and session')
    await panelLeft(page, 'Show the sidebar').click()
    await altF(page, panelLeft(page, 'Show sessions'))
    await altF(page, panelLeft(page, 'Show the sidebar'))
    await panelLeft(page, 'Show the sidebar').click()
    await pick(page, 'Sidebar, list and session')
  },
  'the window widened (full screen) with the drawer open': async (page) => {
    await page.setViewportSize({ width: 900, height: 800 })
    await panelLeft(page, 'Show the sidebar').click()
    await expect(drawer(page)).toBeInViewport()
    await page.setViewportSize({ width: 1440, height: 900 })
  },
}

for (const [way, run] of Object.entries(ways)) {
  test(`no blank column after ${way}, then a filter that matches nothing`, async ({ browser }) => {
    const page = await start(browser, 1440, 900)
    await run(page)
    await page.keyboard.press('Escape')
    await noBlankColumn(page, 1440)
  })
}

test('desktop 1440: three layouts, panel-left with the needs-you count, one drawer, Alt+F', async ({ browser }) => {
  test.setTimeout(60_000) // a long walk through every layout: near 30 s on a busy machine
  const page = await start(browser, 1440, 900)
  // Sidebar, list and session: the switch, three segments, no panel-left, nothing to hide a pane with.
  await expect(switchOf(page).getByRole('radio')).toHaveCount(3)
  await expect(segment(page, 'Sidebar, list and session')).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByRole('button', { name: /^Show (the sidebar|sessions)/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^(Hide the|Focus|Sessions$|Open sidebar)/ })).toHaveCount(0)
  const needs = Number(
    await page
      .getByRole('link', { name: /^Needs you/ })
      .innerText()
      .then((t) => /\d+/.exec(t)?.[0] ?? 0),
  )

  // List and session: the compact switch and panel-left at the list's top-left, "Show the sidebar", with the count.
  await pick(page, 'List and session')
  const showSidebar = panelLeft(page, 'Show the sidebar')
  await expect(showSidebar).toHaveAccessibleName(needs ? new RegExp(`\\(${needs} needs? you\\)`) : 'Show the sidebar')
  if (needs) await expect(showSidebar).toHaveText(String(needs))
  const list = page.getByRole('region', { name: 'Sessions' }).or(page.locator('section[aria-label="Sessions"]')).first()
  const [at, button, pane] = [await switchOf(page).boundingBox(), await showSidebar.boundingBox(), await list.boundingBox()]
  expect(at!.x - pane!.x).toBeLessThan(24) // the switch at the leftmost pane's top-left
  expect(button!.x - (at!.x + at!.width)).toBeLessThan(12) // and the panel-left right beside it
  await showSidebar.click()
  await expect(drawer(page)).toBeInViewport()
  await expect(drawer(page).getByRole('radiogroup', { name: 'Layout' })).toBeVisible() // the switch, at its top-left
  await page.keyboard.press('Escape')
  await expect(drawer(page)).toHaveCount(0)

  // Session only (picked in the drawer's switch): panel-left in the session's header, "Show sessions"; the
  // sidebar and list side by side.
  await showSidebar.click()
  await pick(page, 'Session only')
  await expect(page.getByRole('complementary', { name: 'Navigation' })).toHaveCount(0)
  const showSessions = panelLeft(page, 'Show sessions')
  await expect(showSessions).toBeVisible()
  await expect(switchOf(page)).toHaveCount(0) // the session's header holds the panel-left alone; the switch is in the drawer
  await showSessions.click()
  const open = page.getByRole('dialog', { name: 'Sessions' })
  await expect(open).toBeInViewport()
  const nav = open.getByRole('navigation', { name: 'Sessions' })
  const inner = open.locator('section[aria-label="Sessions"]')
  // The sidebar's top is its first entry, the Inbox, above its Sessions navigation.
  const sidebarTop = open.getByRole('link', { name: /^Inbox/ }).first()
  const [navBox, topBox, listBox] = [await nav.boundingBox(), await sidebarTop.boundingBox(), await inner.boundingBox()]
  expect(navBox!.x).toBeLessThan(listBox!.x) // side by side, as they dock
  expect(Math.abs(topBox!.y - listBox!.y)).toBeLessThan(80)
  await expect(open.getByRole('radio', { name: 'Session only', exact: true })).toHaveAttribute('aria-checked', 'true')

  // The drawer opened: clicked again only while it is not (a click while it still slid shut was lost, CI).
  const openDrawer = () =>
    expect(async () => {
      if ((await page.locator('[aria-modal="true"]').count()) === 0) await showSessions.click()
      await expect(page.locator('[aria-modal="true"]')).toHaveCount(1, { timeout: 2000 })
    }).toPass({ timeout: 15_000 })
  // Closes on a tap outside, Esc, and a session picked (staying in Session only).
  await page.mouse.click(1400, 450)
  await expect(page.getByRole('dialog', { name: 'Sessions' }).and(page.locator('[aria-modal="true"]'))).toHaveCount(0)
  // Open before Esc: an Esc ahead of the drawer did nothing, and the next click then closed it (CI).
  await openDrawer()
  await page.keyboard.press('Escape')
  await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)
  await openDrawer()
  // Settled before a row is picked (it slides in): a CI runner under load once saw the row move for 30 s.
  await expect(open).toHaveCSS('translate', 'none')
  const row = open.locator('a[data-row-link]:not([aria-current])').first()
  await row.click()
  await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)
  await expect(page).not.toHaveURL(/s\/web-app$/)
  await expect(panelLeft(page, 'Show sessions')).toBeVisible()

  // New session, in Session only: in the drawer's list header.
  await showSessions.click()
  await open.getByRole('button', { name: 'New session' }).click()
  await expect(page.getByRole('dialog', { name: /New session/ })).toBeVisible()
  await page.keyboard.press('Escape')

  // Alt+F: back to the layout before Session only, and to it again.
  await page.keyboard.press('Escape')
  await altF(page, panelLeft(page, 'Show the sidebar')) // list and session
  await altF(page, panelLeft(page, 'Show sessions'))
})

test('Fold 900: two segments, the saved layout kept for when it unfolds', async ({ browser }) => {
  const page = await start(browser, 900, 800)
  // Saved: the full layout. Shown: the widest this screen can, list and session.
  await expect(page.getByRole('complementary', { name: 'Navigation' })).toHaveCount(0)
  await panelLeft(page, 'Show the sidebar').click()
  await expect(switchOf(page).getByRole('radio')).toHaveCount(2)
  await expect(segment(page, 'List and session')).toHaveAttribute('aria-checked', 'true')
  await page.keyboard.press('Escape')
  // Unfolded: the saved layout is back, never overwritten by the narrow screen.
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(page.getByRole('complementary', { name: 'Navigation' })).toBeVisible()
  await expect(segment(page, 'Sidebar, list and session')).toHaveAttribute('aria-checked', 'true')
  await page.setViewportSize({ width: 900, height: 800 })

  // Session only on the Fold: one drawer, the sidebar and the list side by side, 576 px of 900.
  await altF(page, panelLeft(page, 'Show sessions'))
  await panelLeft(page, 'Show sessions').click()
  const open = page.getByRole('dialog', { name: 'Sessions' })
  await expect(open).toBeInViewport()
  expect(Math.round((await open.boundingBox())!.width)).toBe(576)
  await expect(open.getByRole('navigation', { name: 'Sessions' })).toBeInViewport()
})

// A car's screen (between lg and xl, touch): in Session only, the list fills the drawer beside the sidebar.
test('car 1100: the list fills its drawer beside the sidebar', async ({ browser }) => {
  const page = await start(browser, 1100, 650, true)
  await altF(page, panelLeft(page, 'Show sessions'))
  await panelLeft(page, 'Show sessions').click()
  const open = page.getByRole('dialog', { name: 'Sessions' })
  const list = open.locator('section[aria-label="Sessions"]')
  await expect(list).toBeInViewport()
  const widths = await list.evaluate((el) => ({
    list: el.getBoundingClientRect().width,
    side: el.previousElementSibling!.getBoundingClientRect().width,
    drawer: el.parentElement!.getBoundingClientRect().width,
  }))
  expect(Math.round(widths.list + widths.side)).toBe(Math.round(widths.drawer))
})

test('phone 390: one pane at a time, panel-left one level up, no switch', async ({ browser }) => {
  const page = await start(browser, 390, 800, true)
  await expect(switchOf(page)).toHaveCount(0)
  await panelLeft(page, 'Show sessions').click()
  const open = page.getByRole('dialog', { name: 'Sessions' })
  await expect(open).toBeInViewport()
  await expect(open.getByRole('navigation', { name: 'Sessions' })).toHaveCount(0) // the list alone: no room for the sidebar beside it
  await page.goto(`${DEMO}#/`)
  await panelLeft(page, 'Show the sidebar').click()
  await expect(page.getByRole('link', { name: 'Daemons' })).toBeInViewport()
  await expect(switchOf(page)).toHaveCount(0)
})

// The switch is never out of reach: in every layout, at the top-left of the leftmost pane showing (with the
// session alone, at the drawer's: the session header's lead zone holds only the panel-left), the shown one
// filled, every segment working from where it sits; the header keeps its controls (the title gives way).
const LEFTMOST: Record<string, string> = {
  'Sidebar, list and session': 'aside[aria-label="Navigation"]',
  'List and session': 'section[aria-label="Sessions"]',
  'Session only': 'section:has([placeholder="Message the agent"])',
}
for (const [width, height, layouts] of [
  [1440, 900, ['Sidebar, list and session', 'List and session', 'Session only']],
  [1100, 650, ['Sidebar, list and session', 'List and session', 'Session only']],
  [900, 800, ['List and session', 'Session only']],
] as const) {
  test(`${width}: the switch at the leftmost pane's top-left in every layout, each segment working there`, async ({ browser }) => {
    test.setTimeout(90_000) // every pair of layouts, each a re-layout of the whole app
    const page = await start(browser, width, height)
    /** The layout `layout`, the drawer shut: picked in the docked switch, or in the drawer's while the session is alone. */
    const reach = async (layout: string) => {
      const alone = (await switchOf(page).count()) === 0
      if (alone && layout === 'Session only') return
      if (alone) await panelLeft(page, 'Show sessions').click()
      if ((await segment(page, layout).getAttribute('aria-checked')) !== 'true') await pick(page, layout)
    }
    for (const from of layouts) {
      for (const to of layouts) {
        if (to === from) continue
        await reach(from)
        const header = page.locator(LEFTMOST[from]).first().locator('header').first()
        if (from !== 'Sidebar, list and session') {
          // The panel-left at the header's top-left, and the header's controls still all there: the title truncates first.
          const pane = (await page.locator(LEFTMOST[from]).first().boundingBox())!
          await expect(header.getByRole('button', { name: /^Show (the sidebar|sessions)/ })).toBeInViewport()
          const actions = header.getByRole('button', { name: from === 'Session only' ? 'More actions' : 'New session' }).first()
          await expect(actions).toBeInViewport()
          expect((await actions.boundingBox())!.x + 32).toBeLessThanOrEqual(pane.x + pane.width + 1)
        }
        let pane = (await page.locator(LEFTMOST[from]).first().boundingBox())!
        if (from === 'Session only') {
          // No switch in the session's header: one click on its panel-left shows the drawer, the switch at its top-left.
          await expect(header.getByRole('radiogroup', { name: 'Layout' })).toHaveCount(0)
          await panelLeft(page, 'Show sessions').click()
          await expect(drawer(page)).toBeInViewport()
          await expect(drawer(page)).toHaveCSS('translate', 'none') // settled
          pane = (await drawer(page).boundingBox())!
        }
        await expect(switchOf(page)).toHaveCount(1)
        await expect(switchOf(page)).toBeInViewport()
        await expect(switchOf(page).getByRole('radio')).toHaveCount(layouts.length)
        await expect(segment(page, from)).toHaveAttribute('aria-checked', 'true')
        await expect(segment(page, from)).toHaveAttribute('title', from)
        const at = (await switchOf(page).boundingBox())!
        expect(at.x - pane.x).toBeLessThan(24) // the top-left of the leftmost pane (or the drawer)
        expect(at.y - pane.y).toBeLessThan(32)
        await pick(page, to)
        await expect(page.getByRole('complementary', { name: 'Navigation' })).toHaveCount(to === 'Sidebar, list and session' ? 1 : 0)
        if (to !== 'Session only') await expect(segment(page, to)).toHaveAttribute('aria-checked', 'true')
        else await expect(switchOf(page)).toHaveCount(0)
      }
    }
  })
}

// A phone with a session open: the list's drawer, and from it the sidebar one level further left (a drawer over
// it), by its panel-left or a swipe right on the list; a swipe left, Esc or Back closes one level at a time.
/** A level closed by Esc, a swipe or a tap outside takes its history entry back a moment later
 *  (`useDrawerHistory`): wait for that before the next Back, or the two traversals overlap and the browser
 *  drops one (a person's Back within those ~50 ms is the same race, rare enough to leave). */
const historyAt = (page: Page, level: number) =>
  page.waitForFunction((n) => ((history.state as Record<string, unknown> | null)?.muxtowerDrawer ?? 0) === n, level)
const sidebarOver = (page: Page) => page.locator('[role="dialog"][aria-label="Navigation"]') // shut, it is inert: out of the a11y tree

/** A finger dragged across the screen through the browser's own touch input (it scrolls what it would). */
async function drag(page: Page, from: { x: number; y: number }, to: { x: number; y: number }, steps = 10) {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [from] })
  for (let i = 1; i <= steps; i++) {
    const at = { x: from.x + ((to.x - from.x) * i) / steps, y: from.y + ((to.y - from.y) * i) / steps }
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [at] })
  }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await cdp.detach()
}

async function openList(page: Page) {
  await panelLeft(page, 'Show sessions').click()
  await expect(page.getByRole('dialog', { name: 'Sessions' })).toHaveAttribute('aria-modal', 'true')
}

for (const [width, height] of [
  [360, 800],
  [412, 900],
] as const) {
  test(`phone ${width}: the sidebar one level left of the list's drawer, by its button or a swipe; one level back at a time`, async ({
    browser,
  }) => {
    const page = await start(browser, width, height, true)
    await openList(page)
    const list = page.getByRole('dialog', { name: 'Sessions' })
    await expect(sidebarOver(page)).toHaveAttribute('inert', '') // shut: out of reach
    // The button in the list's header.
    await list.getByRole('button', { name: /^Show the sidebar/ }).click()
    await expect(sidebarOver(page)).toHaveAttribute('aria-modal', 'true')
    await expect(page.getByRole('link', { name: 'Daemons' })).toBeInViewport()
    // Back closes the sidebar only; the list's drawer stays.
    await page.goBack()
    await expect(sidebarOver(page)).toHaveAttribute('inert', '')
    await expect(list).toHaveAttribute('aria-modal', 'true')
    await expect(list.getByRole('button', { name: /^Show the sidebar/ })).toBeFocused() // the focus back where it was
    // A swipe right on the list pulls the sidebar; a swipe left on it puts it back.
    const box = (await list.boundingBox())!
    const y = box.y + box.height * 0.6
    await drag(page, { x: 60, y }, { x: width - 40, y: y + 8 })
    await expect(sidebarOver(page)).toHaveAttribute('aria-modal', 'true')
    await expect(page.getByRole('link', { name: 'Daemons' })).toBeInViewport()
    await drag(page, { x: width * 0.6, y }, { x: 10, y: y + 8 })
    await expect(sidebarOver(page)).toHaveAttribute('inert', '')
    await expect(list).toHaveAttribute('aria-modal', 'true')
    await historyAt(page, 1)
    // Esc, one level at a time too.
    await list.getByRole('button', { name: /^Show the sidebar/ }).click()
    await expect(sidebarOver(page)).toHaveAttribute('aria-modal', 'true')
    await page.keyboard.press('Escape')
    await expect(sidebarOver(page)).toHaveAttribute('inert', '')
    await expect(list).toHaveAttribute('aria-modal', 'true')
    await historyAt(page, 1)
    // Back from the list's drawer: the session, still open.
    await page.goBack()
    await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)
    await expect(page.getByPlaceholder('Message the agent')).toBeVisible()
    expect(page.url()).toContain('/s/web-app')
  })
}

test('phone 360: a scroll down the list in its drawer scrolls it, and pulls no sidebar', async ({ browser }) => {
  const page = await start(browser, 360, 800, true)
  await openList(page)
  const body = page.getByRole('dialog', { name: 'Sessions' }).locator('[data-component="session list"] > :last-child')
  const before = await body.evaluate((el) => el.scrollTop)
  // Up the screen, drifting a little to the right as a thumb does.
  await drag(page, { x: 120, y: 650 }, { x: 150, y: 250 })
  await expect.poll(() => body.evaluate((el) => el.scrollTop)).toBeGreaterThan(before + 100)
  await expect(sidebarOver(page)).toHaveAttribute('inert', '')
})

test('phone 360: a scope picked in the sidebar over the list shows that list, and Back skips no dead entry', async ({ browser }) => {
  const page = await start(browser, 360, 800, true)
  await openList(page)
  await page
    .getByRole('dialog', { name: 'Sessions' })
    .getByRole('button', { name: /^Show the sidebar/ })
    .click()
  await sidebarOver(page)
    .getByRole('link', { name: /^Archived/ })
    .click()
  await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Archived' })).toBeVisible()
  await page.goBack()
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible() // the session it was opened from
  expect(page.url()).toContain('/s/web-app')
  // Not the list's drawer entry left under the sidebar's (the same address): stepped over, to the session's own.
  await expect.poll(() => page.evaluate(() => (history.state as Record<string, unknown> | null)?.muxtowerDrawer ?? null)).toBeNull()
})
