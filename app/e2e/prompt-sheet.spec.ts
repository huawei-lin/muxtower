// The agent's prompt docked where the message box is (`DockedPrompt`): what lower tests cannot see is its real
// layout (it takes the box's place, never more than half the pane, a long form scrolling inside it) and the
// terminal view, where the prompt is the terminal's own: a line over it, the key pad open. On the demo's
// made-up hub, `?prompt=<kind>` (`demo/prompt-knob.ts`) makes shop-api wait on a prompt of that kind.
import { expect, test, type Browser } from '@playwright/test'
import { openDemo } from './demo'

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

test('a digit picks the option it numbers, from the page', async ({ browser }) => {
  const { page, sheet } = await start(browser, 1280, false, 'permission')
  await page.keyboard.press('1')
  await expect(sheet).toBeHidden() // answered: the session works on
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible()
  await page.close()
})
