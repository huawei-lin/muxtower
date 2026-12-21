// What only a real browser's layout shows, on the demo's made-up hub: in every layout the panes' headers keep
// their controls inside the pane (the plan-usage chip once pushed New session past the list's edge, 0.1.224),
// and on a phone the list's drawer and the sidebar over it open, by button and by swipe, and close one level at
// a time. The layouts' rules themselves (which a width offers, Alt+F, the saved one kept, the drawer's history,
// the page a push drawer moved put back) are vitest's: lib/layout-prefs, lib/layout-drawer, ui/push-drawer.
import { expect, test, type Browser, type Locator, type Page } from '@playwright/test'
import type { Session } from '../src/lib/api/types'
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

// The switch is never out of reach: in every layout, at the top-left of the leftmost pane showing (with the
// session alone, at the drawer's: the session header's lead zone holds only the panel-left), the shown one
// filled, picking each layout in turn; the header keeps its controls (the title gives way).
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
  test(`${width}: in every layout the switch is at the sidebar's top-left and the headers' controls stay in their pane`, async ({
    browser,
  }) => {
    test.setTimeout(60_000) // a re-layout of the whole app per layout
    const page = await start(browser, width, height)
    /** The switch on screen: docked, or at the top-left of the drawer the panel-left opens (settled). */
    const showSwitch = async () => {
      if ((await page.getByRole('complementary', { name: 'Navigation' }).count()) > 0) return // docked
      await page
        .getByRole('button', { name: /^Show (the sidebar|sessions)/ })
        .first()
        .click()
      await expect(drawer(page)).toBeInViewport()
      await expect(drawer(page)).toHaveCSS('translate', 'none')
    }
    for (const layout of layouts) {
      await showSwitch()
      if ((await segment(page, layout).getAttribute('aria-checked')) !== 'true') await pick(page, layout)
      else if ((await page.locator('[aria-modal="true"]').count()) > 0) {
        await page.keyboard.press('Escape')
        await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)
      }
      const pane = (await page.locator(LEFTMOST[layout]).first().boundingBox())!
      const header = page.locator(LEFTMOST[layout]).first().locator('header').first()
      if (layout !== 'Sidebar, list and session') {
        // The panel-left alone at the header's top-left, and the header's controls all inside the pane: the
        // title (and the plan-usage chip) give way first.
        await expect(header.getByRole('button', { name: /^Show (the sidebar|sessions)/ })).toBeInViewport()
        const actions = header.getByRole('button', { name: layout === 'Session only' ? 'More actions' : 'New session' }).first()
        await expect(actions).toBeInViewport()
        expect((await actions.boundingBox())!.x + 32).toBeLessThanOrEqual(pane.x + pane.width + 1)
      }
      // The switch at the top-left of the sidebar, docked or in the drawer.
      await showSwitch()
      const at = (await switchOf(page).boundingBox())!
      const side = (await (layout === 'Sidebar, list and session' ? page.locator(LEFTMOST[layout]).first() : drawer(page)).boundingBox())!
      expect(at.x - side.x).toBeLessThan(24)
      expect(at.y - side.y).toBeLessThan(32)
      if ((await page.locator('[aria-modal="true"]').count()) > 0) {
        await page.keyboard.press('Escape')
        await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)
      }
    }
  })
}

// A phone with a session open: the list's drawer, and from it the sidebar one level further left (a drawer over
// it), by its panel-left or a swipe right on the list; a swipe left, Esc or Back closes one level at a time.
/** A level closed by Esc, a swipe or a tap outside takes its history entry back a moment later
 *  (`components/ui/back-stack.ts`; each entry says how many layers are open on it): wait for that before the next Back, or the two traversals overlap and the browser
 *  drops one (a person's Back within those ~50 ms is the same race, rare enough to leave). */
const historyAt = (page: Page, level: number) =>
  page.waitForFunction((n) => ((history.state as Record<string, unknown> | null)?.muxtowerLayers ?? 0) === n, level)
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

/** Where its left edge is now, to the pixel (a drawer, or the page a drawer pushed, sliding into place). */
const leftOf = (el: Locator) => el.evaluate((e) => Math.round(e.getBoundingClientRect().left))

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
    await expect(page.getByRole('link', { name: 'Settings' })).toBeInViewport()
    // Back closes the sidebar only; the list's drawer stays.
    await page.goBack()
    await expect(sidebarOver(page)).toHaveAttribute('inert', '')
    await expect(list).toHaveAttribute('aria-modal', 'true')
    await expect(list.getByRole('button', { name: /^Show the sidebar/ })).toBeFocused() // the focus back where it was
    // A swipe right on the list pulls the sidebar; a swipe left on it puts it back. The swipe right comes at once,
    // as a quick hand's does: shut, the sidebar slides the page it pushed back over 200 ms, so it may begin left
    // of the list, on the page's shell, and pulls all the same (`startsPullBeside`, whose rules
    // use-sidebar-pull.test.tsx checks: this run lands in the slide only now and then). The swipe left waits for
    // the sidebar to be in place, as it begins on the sidebar.
    const box = (await list.boundingBox())!
    const y = box.y + box.height * 0.6
    await drag(page, { x: 60, y }, { x: width - 40, y: y + 8 })
    await expect(sidebarOver(page)).toHaveAttribute('aria-modal', 'true')
    await expect(page.getByRole('link', { name: 'Settings' })).toBeInViewport()
    await expect.poll(() => leftOf(sidebarOver(page))).toBe(0)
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

// Nothing overflows sideways with a session open on a phone, or a touch screen wide enough for the list beside it
// (jsdom sees no overflow): the page no wider than the window, the session's header and composer inside it, and
// every control of the header, ⋯ included, inside its pane (the title and the meta line give way first).
for (const [width, height] of [
  [360, 800],
  [880, 800],
] as const) {
  test(`touch ${width}: a session open, nothing overflows; the header's controls, ⋯ included, in their pane`, async ({ browser }) => {
    const page = await (await browser.newContext({ viewport: { width, height }, hasTouch: true, isMobile: true })).newPage()
    await page.goto(`${DEMO}#/d/demo/s/web-app`)
    await expect(page.getByPlaceholder('Message the agent')).toBeVisible({ timeout: 20_000 }) // a cold dev server's first page
    const pane = page.locator(LEFTMOST['Session only']!).first()
    const header = pane.locator('header').first()
    await expect(header.getByRole('button', { name: 'More actions' })).toBeVisible()
    await expect
      .poll(() => page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth), {
        message: 'the page is wider than the window by (px)',
      })
      .toBeLessThanOrEqual(0)
    const box = (await pane.boundingBox())!
    for (const part of [header, page.locator('[data-component="composer"]')]) {
      const at = (await part.boundingBox())!
      expect(at.x + at.width).toBeLessThanOrEqual(width + 0.5)
    }
    const controls = await header
      .getByRole('button')
      .evaluateAll((els) =>
        els
          .filter((el) => el.getClientRects().length > 0)
          .map((el) => ({ name: el.getAttribute('aria-label') ?? el.textContent, right: el.getBoundingClientRect().right })),
      )
    expect(controls.map((c) => c.name)).toContain('More actions')
    for (const c of controls) expect(c.right, `${c.name}'s right edge`).toBeLessThanOrEqual(box.x + box.width + 0.5)
  })
}

// The context bar runs along a row's avatar (which is then a button of its own): a row with it is as tall as
// one without, and every row is one height (its three lines, whatever they hold), in a real layout.
for (const [width, touch] of [
  [390, true],
  [1280, false],
] as const)
  test(`${touch ? 'phone' : 'mouse'} ${width}: a row with the context bar is as tall as one without; marks stay inside the row`, async ({
    browser,
  }) => {
    const page = await (await browser.newContext({ viewport: { width, height: 844 }, hasTouch: touch, isMobile: touch })).newPage()
    await page.goto(DEMO)
    const bar = page.getByRole('img', { name: /^Context \d+% of/ }).first()
    await expect(bar).toBeVisible({ timeout: 20_000 }) // a cold dev server's first page
    const rows = await page.locator('a[data-row-link]').evaluateAll((links) =>
      links
        .filter((row) => row.getBoundingClientRect().width > 0)
        .map((row) => {
          const box = row.getBoundingClientRect()
          const marks = [...row.querySelectorAll('[data-icon-chip]')].map((m) => m.getBoundingClientRect().right)
          // The demo uses 16 px shapes. A 20 px vendor mark extends 2 px farther on each side.
          const avatar = row.querySelector('[data-avatar]')!
          const tile = avatar.getBoundingClientRect()
          const logo = avatar.querySelector(':scope > :first-child > [role="img"]')!.getBoundingClientRect()
          const status = avatar.querySelector('[data-state]')!.getBoundingClientRect()
          const name = row.querySelector('[data-row-name]')!.getBoundingClientRect()
          const bar = avatar.querySelector('[data-tile-bar]')?.getBoundingClientRect()
          return {
            bar: bar?.height,
            logo: [logo.width, logo.height],
            centre: [logo.left + logo.width / 2 - tile.left, logo.top + logo.height / 2 - tile.top],
            textGap: name.left - status.right - 2,
            ringInsideRow: status.top - 2 >= box.top && status.right + 2 <= box.right,
            // The status square has a 2 px ring around it.
            gaps: [logo.left - tile.left, logo.top - tile.top, status.left - 2 - logo.right, (bar?.top ?? tile.bottom) - logo.bottom],
            height: box.height,
            right: box.right,
            marks,
          }
        }),
    )
    const withBar = rows.filter((r) => r.bar).map((r) => r.height)
    const without = new Set(rows.filter((r) => !r.bar).map((r) => r.height))
    expect(withBar.length).toBeGreaterThan(0)
    expect(without.size, 'rows without a bar have one height').toBe(1)
    for (const height of withBar) expect(height).toBe([...without][0])
    for (const { logo, centre, gaps, textGap, ringInsideRow, bar, right, marks } of rows) {
      for (const edge of marks) expect(edge).toBeLessThanOrEqual(right + 0.5)
      expect(logo).toEqual([16, 16])
      expect(centre).toEqual([20, 20])
      expect(ringInsideRow).toBe(true)
      expect(textGap).toBeGreaterThanOrEqual(2)
      for (const gap of gaps) expect(gap).toBeGreaterThan(3)
      if (bar) expect(bar).toBe(5)
    }
  })

// A mark opening (a mouse on it, or its row focused from the keyboard: all of the row's marks) grows over the
// name line's start instead of in it: the name keeps its width, nothing under the marks moves.
test('mouse 1280: a mark opening on hover or on the row’s focus moves nothing in its line', async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 844 } })).newPage()
  await page.goto(`${DEMO}#/?group=status`) // the rows it was measured on: grouped by status
  const row = page
    .locator('a[data-row-link]')
    .filter({ has: page.getByRole('img', { name: 'Remote Control: desktop app' }) })
    .first()
  await expect(row).toBeVisible({ timeout: 20_000 })
  const measure = () =>
    row.evaluate((link) => {
      const line = link.querySelector('[data-row-line="name"]')!
      const name = line.children[0]!.getBoundingClientRect()
      const strip = line.querySelector('[data-mark-strip]')!.getBoundingClientRect()
      const labels = [...line.querySelectorAll('[data-mark-strip] [data-chip-label]')].map((l) => l.getBoundingClientRect().width)
      const card = [...document.querySelectorAll('[data-mark-card] [data-mark-item]')]
        .map((l) => l.getBoundingClientRect())
        .map((b) => ({ top: b.top, width: b.width }))
      return { name: name.width, nameLeft: name.left, line: line.getBoundingClientRect().height, strip: strip.width, labels, card }
    })
  const closed = await measure()
  expect(closed.labels.every((w) => w === 0)).toBe(true)
  await row.locator('[data-mark-strip]').getByRole('img', { name: 'Remote Control: desktop app' }).hover()
  await expect.poll(async () => (await measure()).labels.at(-1)).toBeGreaterThan(100) // open, its spring settled
  await page.waitForTimeout(500) // the spring's overshoot back
  const hovered = await measure()
  expect(hovered.strip).toBeGreaterThan(closed.strip)
  expect([hovered.name, hovered.nameLeft, hovered.line]).toEqual([closed.name, closed.nameLeft, closed.line])
  // From the keyboard: the row focused, every mark open in a card under the line, and still nothing moves.
  await page.mouse.move(1270, 5)
  await page.keyboard.press('Shift+Tab') // a key pressed: focus now shows as the keyboard's
  await row.focus()
  await expect(page.locator('[data-mark-card]')).toBeVisible()
  // One a line: each mark (and the machine) under the one before.
  await expect.poll(async () => (await measure()).card.every((item) => item.width > 10)).toBe(true)
  const tops = (await measure()).card.map((item) => item.top)
  expect(tops.length).toBe(closed.labels.length + 1) // the marks and the machine
  for (let i = 1; i < tops.length; i++) expect(tops[i]!).toBeGreaterThan(tops[i - 1]!)
  const focused = await measure()
  expect([focused.name, focused.nameLeft, focused.line]).toEqual([closed.name, closed.nameLeft, closed.line])
})

// A settings row on a phone: the label and help give way (wrapped or cut), the control stays whole, inside the
// row; a wide control (a per-runtime list) goes under its label instead (docs/design.md › Settings from the app).
test('phone 390: every settings row keeps its control whole, inside the row', async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true })).newPage()
  for (const category of ['notifications', 'sessions', 'voice', 'teams']) {
    await page.goto(`${DEMO}#/settings/${category}`)
    const rows = page.locator('[data-setting]:not(section):has(fieldset)')
    await expect(rows.first()).toBeVisible({ timeout: 20_000 })
    for (const row of await rows.all()) {
      if (!(await row.isVisible())) continue // under a shut More
      const box = (await row.boundingBox())!
      const control = (await row.locator('fieldset').boundingBox())!
      expect(control.x, `${category}: a control starts inside its row`).toBeGreaterThanOrEqual(box.x - 0.5)
      expect(control.x + control.width, `${category}: a control ends inside its row`).toBeLessThanOrEqual(box.x + box.width + 0.5)
      expect(
        await row.locator('fieldset').evaluate((f) => f.scrollWidth <= f.clientWidth + 1),
        `${category}: nothing cut in a control`,
      ).toBe(true)
    }
  }
})

// Plan usage at a glance at every width: exactly one chip shows, never two and never none where there is room
// (`usePanes().readingIn`): the docked sidebar's block, else the chip beside the list's search, else, with the
// session alone on screen, the chip in the session's header; a phone with a session open shows the session alone,
// no chip. On the list alone and with a session (each layout), with a mouse and a finger; the chip beside the search
// never cuts its placeholder.
const usageChips = (page: Page) => page.getByRole('button', { name: 'Plan usage' })
const visibleChips = (page: Page) =>
  usageChips(page).evaluateAll((all) =>
    all
      .filter((e) => e.checkVisibility() && e.getBoundingClientRect().width > 0)
      .map((e) =>
        e.closest('aside[aria-label="Navigation"]')
          ? 'sidebar'
          : e.closest('section[aria-label="Sessions"]')
            ? 'list'
            : e.closest('[data-component="session"]')
              ? 'session'
              : 'elsewhere',
      ),
  )
const WIDTHS = [320, 360, 390, 412, 600, 767, 768, 800, 900, 1023, 1024, 1100, 1279, 1280, 1440, 1920]
/** Where the one chip is at a width: `layout` the saved one (on a phone, none applies). */
function expectedChips(width: number, session: boolean, layout: 'Sidebar, list and session' | 'Session only'): string[] {
  if (width < 768) return session ? [] : ['list']
  if (session && layout === 'Session only') return ['session']
  return width >= 1024 ? ['sidebar'] : ['list']
}

for (const [where, hash, layout] of [
  ['the list', '#/', 'Sidebar, list and session'],
  ['a session open', '#/d/demo/s/web-app', 'Sidebar, list and session'],
  ['the session alone', '#/d/demo/s/web-app', 'Session only'],
] as const) {
  for (const touch of [false, true]) {
    test(`plan usage: exactly one chip at every width, ${where}${touch ? ', a finger' : ''}`, async ({ browser }) => {
      test.setTimeout(60_000)
      const page = await (await browser.newContext({ viewport: { width: 1440, height: 800 }, hasTouch: touch, isMobile: touch })).newPage()
      await page.goto(`${DEMO}${hash}`)
      await expect(usageChips(page).first()).toBeAttached({ timeout: 20_000 }) // a cold dev server's first page
      if (layout === 'Session only') await pick(page, layout) // the switch, docked at this width
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: 800 })
        const expected = expectedChips(width, hash !== '#/', layout)
        await expect.poll(() => visibleChips(page), { message: `${width} px` }).toEqual(expected)
        if (expected[0] !== 'list') continue
        // Beside the search, the search keeps its placeholder whole.
        const search = page.getByRole('searchbox', { name: 'Search sessions' })
        const fits = await search.evaluate((e: HTMLInputElement) => {
          const style = getComputedStyle(e)
          const context = document.createElement('canvas').getContext('2d')!
          context.font = style.font
          const room = e.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)
          return context.measureText(e.placeholder).width <= room
        })
        expect(fits, `${width} px: the search's placeholder whole`).toBe(true)
      }
    })
  }
}

test('plan usage, 900: a resting mouse opens every account with the way to its settings; leaving closes it', async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 900, height: 800 } })).newPage()
  await page.goto(`${DEMO}#/`)
  const chip = page.locator('section[aria-label="Sessions"]').getByRole('button', { name: 'Plan usage' })
  await expect(chip).toBeVisible({ timeout: 20_000 })
  await chip.hover()
  const details = page.getByRole('dialog', { name: 'Plan usage' })
  await expect(details).toBeVisible()
  await expect(details.getByRole('region')).not.toHaveCount(0)
  await expect(details.getByRole('link', { name: 'Plan usage settings' })).toBeVisible()
  await page.mouse.move(890, 790)
  await expect(details).toBeHidden()
})

// The hub's machine page on a phone: a long "New sessions in" path wraps inside its own column, never over its
// label; a row of choice buttons ("Sessions started by an agent") goes under its label, which keeps its words on a
// line or two instead of one a line. The path is made long in the page itself: the demo's is short.
test('phone 412: the hub machine page keeps each label clear of its control', async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 412, height: 915 }, hasTouch: true, isMobile: true })).newPage()
  await page.goto(`${DEMO}#/settings/machines/demo/build-box`)
  const folderRow = page.locator('div:has(> div > div > span:text-is("New sessions in"))').last()
  await expect(folderRow).toBeVisible({ timeout: 20_000 })
  await folderRow
    .locator('code')
    .evaluate((c) => (c.textContent = '/home/dev/projects/acme-web-app-experiments/worktrees/checkout-redesign'))
  const label = (await folderRow.getByText('New sessions in', { exact: true }).boundingBox())!
  const path = (await folderRow.locator('code').boundingBox())!
  const row = (await folderRow.boundingBox())!
  const apart = label.x + label.width <= path.x + 0.5 || label.y + label.height <= path.y + 0.5
  expect(apart, 'the path clear of its label').toBe(true)
  expect(path.x + path.width, 'the path inside its row').toBeLessThanOrEqual(row.x + row.width + 0.5)
  await page.screenshot({ path: test.info().outputPath('machine-page-folder.png') })

  const agentRow = page.locator('[data-setting="notify.agent_started"]')
  await agentRow.scrollIntoViewIfNeeded()
  const words = agentRow.getByText('Sessions started by an agent', { exact: true })
  const lines = await words.evaluate((e) => Math.round(e.getBoundingClientRect().height / parseFloat(getComputedStyle(e).lineHeight)))
  expect(lines, 'its label on a line or two').toBeLessThanOrEqual(2)
  const control = (await agentRow.locator('fieldset').boundingBox())!
  const box = (await agentRow.boundingBox())!
  expect(control.x + control.width, 'its control inside the row').toBeLessThanOrEqual(box.x + box.width + 0.5)
  await agentRow.screenshot({ path: test.info().outputPath('machine-page-agent-started-row.png') })
})

test('a role row gives the name more room than a long project tag after its marks', async ({ page }) => {
  await page.setViewportSize({ width: 368, height: 844 })
  await page.goto(`${DEMO}?clip`)
  await page.getByRole('button', { name: 'List options' }).click({ timeout: 20_000 })
  await page.getByRole('menuitemradio', { name: 'Role', exact: true }).click()
  await expect(page.getByRole('region', { name: 'PM', exact: true })).toBeVisible({ timeout: 20_000 })
  const project = 'acme/customer-tools'
  await page.evaluate((project) => {
    const clip = (window as unknown as { muxtowerClip: { add: (fields: Partial<Session>) => void } }).muxtowerClip
    clip.add({ id: 'map', name: 'Map event names', team_role: 'worker', project })
    clip.add({
      id: 'metrics',
      name: 'Metrics migration',
      team_role: 'PM',
      project,
      project_source: 'set',
      cwd: '/home/dev/code/metrics',
      machine: 'laptop',
      notify: 'needs',
      auto_read: true,
    })
  }, project)
  const row = page.locator('[data-row-link]').filter({ hasText: 'Metrics migration' })
  const tag = row.getByTitle(project)
  await expect(tag).toHaveText(project)
  await page.evaluate(() => document.fonts.ready.then(() => undefined))
  for (const width of [368, 320]) {
    await page.setViewportSize({ width, height: 844 })
    const name = (await row.locator('[data-row-name]').boundingBox())!
    const label = (await tag.boundingBox())!
    const marks = (await row.locator('[data-mark-strip]').boundingBox())!
    expect(name.width).toBeGreaterThan(label.width)
    expect(label.width).toBeGreaterThan(0)
    expect(label.x + label.width).toBeLessThanOrEqual(marks.x)
  }
  await page.getByRole('button', { name: 'List options' }).click()
  await page.getByRole('menuitemradio', { name: 'Status', exact: true }).click()
  const other = page.locator('[data-row-link]').filter({ hasText: 'Map event names' })
  await expect(other).toBeVisible()
  await page.getByRole('searchbox', { name: 'Search sessions' }).fill('role:pm')
  await expect(other).toHaveCount(0)
  await expect(row).toBeVisible()
  await expect(tag).toHaveCount(0)
})
