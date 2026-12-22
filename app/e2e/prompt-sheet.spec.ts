// The agent's prompt docked where the message box is (`DockedPrompt`): what lower tests cannot see is its real
// layout (it takes the box's place, never more than half the pane, a long form scrolling inside it) and the
// terminal view, where the prompt is the terminal's own: a line over it, the key pad open. On the demo's
// made-up hub, `?prompt=<kind>` (`demo/prompt-knob.ts`) makes shop-api wait on a prompt of that kind.
import { expect, test, type Browser, type Locator, type Page } from '@playwright/test'
import { PROMPT_ARM_MS } from '../src/lib/shortcuts'
import { openDemo } from './demo'
import { messageBox } from './message-box'

async function start(browser: Browser, width: number, touch: boolean, kind: string) {
  const page = await openDemo(browser, `?prompt=${kind}#/d/demo/s/shop-api`, {
    viewport: { width, height: 760 },
    hasTouch: touch,
    isMobile: touch,
  })
  const sheet = page.getByRole('region', { name: 'Needs you' })
  await expect(sheet).toBeVisible()
  return { page, sheet }
}

/** Nothing wider than the page, nor than the sheet: every tab and button inside it, none cut off. */
async function noOverflow(page: Page, sheet: Locator) {
  const width = await page.evaluate(() => document.documentElement.clientWidth)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  for (const el of await sheet.locator('button, [role="radio"]').all()) {
    if (!(await el.isVisible())) continue
    const box = (await el.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(width + 0.5)
  }
}

for (const [width, touch] of [
  [368, true],
  [1280, false],
] as const) {
  test.describe(`at ${width} px${touch ? ', touch' : ''}`, () => {
    test('a permission takes the message box’s place; Reply brings the box back, the prompt put aside in a line', async ({ browser }) => {
      const { page, sheet } = await start(browser, width, touch, 'permission')
      await expect(page.getByPlaceholder('Message the agent')).toBeHidden()
      const box = (await sheet.boundingBox())!
      expect(box.y + box.height).toBeGreaterThan(760 - 2) // docked at the bottom
      await sheet.getByRole('button', { name: 'Reply' }).click()
      await expect(page.getByPlaceholder('Message the agent')).toBeVisible()
      await expect(sheet).toBeHidden()
      await page.getByRole('button', { name: 'Back to it' }).click()
      await expect(page.getByRole('region', { name: 'Needs you' })).toBeVisible()
      await page.close()
    })

    test('a long form stays within half the pane and scrolls inside', async ({ browser }) => {
      const { page, sheet } = await start(browser, width, touch, 'form')
      // Its own height against its pane's (the session's, header included).
      const [own, pane] = await sheet.evaluate((el) => [
        el.getBoundingClientRect().height,
        el.parentElement!.getBoundingClientRect().height,
      ])
      expect(own).toBeLessThanOrEqual(pane / 2 + 1)
      // Its body (the last part) scrolls inside it, the line above staying put; a phone's half is too short
      // for the whole form.
      const body = await sheet.evaluate((el) => ({ scroll: el.lastElementChild!.scrollHeight, client: el.lastElementChild!.clientHeight }))
      if (width === 368) expect(body.scroll).toBeGreaterThan(body.client)
      await expect(sheet.getByRole('radiogroup', { name: 'Questions' })).toBeVisible()
      await noOverflow(page, sheet)
      await page.close()
    })

    test('an answer of the owner’s own: its field opens in the sheet, in view, and sends from there', async ({ browser }) => {
      const { page, sheet } = await start(browser, width, touch, 'single')
      await sheet.getByRole('button', { name: /Type your own answer/ }).click()
      const field = sheet.getByRole('textbox', { name: 'Your own answer' })
      await expect(field).toBeFocused()
      await expect(field).toBeInViewport({ ratio: 1 })
      await field.fill('Only for timeouts, 只重试一次')
      await expect(sheet.getByRole('button', { name: 'Send' })).toBeInViewport({ ratio: 1 })
      await noOverflow(page, sheet)
      await field.press('Enter')
      await expect(sheet).toBeHidden()
      await page.close()
    })

    for (const [kind, name, near, where] of [
      ['permission', 'Deny', /^No, and tell Claude/, 'under'],
      ['single', 'Cancel', /Type your own answer/, 'under'],
      ['multi', 'Cancel', 'Submit answers', 'beside'],
      ['form', 'Cancel', 'Next', 'beside'],
    ] as const)
      test(`${name} on a ${kind}: ${where} its last control, and it answers`, async ({ browser }) => {
        const { page, sheet } = await start(browser, width, touch, kind)
        const out = sheet.getByRole('button', { name, exact: true })
        await out.scrollIntoViewIfNeeded()
        const [own, other] = [(await out.boundingBox())!, (await sheet.getByRole('button', { name: near }).boundingBox())!]
        if (where === 'beside') {
          expect(own.x).toBeGreaterThanOrEqual(other.x + other.width)
          expect(Math.abs(own.y + own.height / 2 - (other.y + other.height / 2))).toBeLessThanOrEqual(1)
        } else {
          // The options' width and edge, a gap like theirs (8 px).
          expect(own.x).toBeCloseTo(other.x, 0)
          expect(own.width).toBeCloseTo(other.width, 0)
          expect(own.y - (other.y + other.height)).toBeCloseTo(8, 0)
        }
        await noOverflow(page, sheet)
        await page.waitForTimeout(PROMPT_ARM_MS + 100)
        await page.keyboard.press('Escape') // on the page: a stray one answers nothing
        await expect(sheet).toBeVisible()
        await out.click()
        await expect(sheet).toBeHidden()
        await page.close()
      })

    test('the terminal view: no sheet, a line saying it waits, the key pad open', async ({ browser }) => {
      const { page } = await start(browser, width, touch, 'permission')
      await page.getByRole('radio', { name: /^Terminal/ }).click()
      await expect(page.getByRole('region', { name: 'Needs you' })).toBeHidden()
      await expect(page.getByText('Needs you: Allow Bash?')).toBeVisible()
      await expect(page.getByRole('toolbar', { name: 'Keys' })).toBeVisible()
      await expect(page.getByPlaceholder('Message the agent')).toBeVisible()
      await page.getByRole('button', { name: 'Answer here' }).click()
      await expect(page.getByRole('region', { name: 'Needs you' })).toBeVisible()
      await page.close()
    })
  })
}

test('the narrowest phone (320): the form’s tabs scroll inside their row, the page never wider, the one shown whole', async ({
  browser,
}) => {
  const { page, sheet } = await start(browser, 320, true, 'form')
  const tabs = sheet.getByRole('radiogroup', { name: 'Questions' })
  await expect(tabs).toBeVisible()
  // Three headers (one CJK) and Submit are wider than 320: the row scrolls sideways itself (`Segmented`).
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  const [row] = await tabs.evaluate((el) => [el.getBoundingClientRect().right])
  expect(row).toBeLessThanOrEqual(320)
  // Next to the review: its tab scrolled in, whole.
  for (let i = 0; i < 3; i++) await sheet.getByRole('button', { name: /^Next/ }).click()
  const submit = tabs.getByRole('radio', { name: /Submit/ })
  await expect(submit).toBeChecked()
  const shown = await submit.evaluate((el) => {
    const own = el.getBoundingClientRect()
    const row = el.parentElement!.getBoundingClientRect()
    return own.left >= row.left - 0.5 && own.right <= row.right + 0.5
  })
  expect(shown).toBe(true)
  await page.close()
})

test('a session with nothing pending shows no prompt: its message box at once', async ({ browser }) => {
  const page = await openDemo(browser, '#/d/demo/s/docs', { viewport: { width: 1280, height: 760 } })
  await messageBox(page, { prompt: false })
  await page.close()
})

test('a prompt that comes while the owner types starts aside: the box keeps the focus, a digit stays text', async ({ browser }) => {
  // plan-launch: a conversation and no terminal, asking nothing until `muxtowerAsk` (`demo/prompt-knob.ts`).
  const page = await openDemo(browser, '?prompt=permission&later=plan-launch#/d/demo/s/plan-launch', {
    viewport: { width: 1280, height: 760 },
  })
  const box = await messageBox(page, { prompt: false })
  await box.click()
  await page.keyboard.type('I have ')
  await page.evaluate(() => (window as unknown as { muxtowerAsk: () => void }).muxtowerAsk())
  await expect(page.getByRole('button', { name: 'Back to it' })).toBeVisible()
  await page.waitForTimeout(PROMPT_ARM_MS + 100) // past the arming: nothing but the guard stands in the way
  await page.keyboard.type('2 ideas')
  await expect(box).toHaveValue('I have 2 ideas')
  await expect(box).toBeFocused()
  await expect(page.getByRole('region', { name: 'Needs you' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Back to it' })).toBeVisible() // still waiting: nothing was answered
  await page.close()
})

test('a digit picks the option it numbers, from the page, once the prompt has shown a moment', async ({ browser }) => {
  const { page, sheet } = await start(browser, 1280, false, 'permission')
  await page.waitForTimeout(PROMPT_ARM_MS + 100)
  await page.keyboard.press('1')
  await expect(sheet).toBeHidden() // answered: the session works on
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible()
  await page.close()
})
