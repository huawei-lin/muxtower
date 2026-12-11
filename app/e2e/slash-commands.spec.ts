// Slash commands sent before, on the demo (`demo/slash-commands.ts`: a few made up, kept on its hub): `/` at the
// start of the empty box offers those used twice or more for the session's runtime, the most used first; typing
// filters; Enter puts the command in the box and sends nothing; its × forgets it. `MUXTOWER_SLASH_SHOTS=<dir>`
// also saves the list open at 390 px (touch) and on a desktop, light and dark.
import { expect, test, type Browser } from '@playwright/test'
import { DEMO } from './demo'

async function open(browser: Browser, width: number, height: number, touch: boolean, dark = false) {
  const context = await browser.newContext({
    viewport: { width, height },
    hasTouch: touch,
    isMobile: touch,
    colorScheme: dark ? 'dark' : 'light',
  })
  const page = await context.newPage()
  await page.goto(`${DEMO}#/d/demo/s/web-app`)
  const box = page.getByPlaceholder('Message the agent')
  await expect(box).toBeVisible({ timeout: 20_000 })
  return { page, box, list: page.getByRole('listbox', { name: 'Slash commands used before' }) }
}

test('/ offers the commands used before; Enter inserts without sending; × forgets', async ({ browser }) => {
  const { page, box, list } = await open(browser, 1280, 800, false)
  await box.click()
  await box.pressSequentially('/')
  await expect(list).toBeVisible()
  await expect(list.getByRole('option')).toHaveText([/\/compact/, /\/model opus/, /\/clear/, /\/review/, /\/context/])
  await box.pressSequentially('c')
  await expect(list.getByRole('option')).toHaveText([/\/compact/, /\/clear/, /\/context/]) // not /cost: used once
  await box.press('ArrowDown')
  await box.press('Enter')
  await expect(box).toHaveValue('/clear ') // still in the box: a send empties it at once
  await expect(list).toBeHidden()

  await box.fill('')
  await box.pressSequentially('/')
  await list.getByRole('button', { name: 'Forget /review' }).click()
  await expect(list.getByRole('option')).toHaveText([/\/compact/, /\/model opus/, /\/clear/, /\/context/])
  await expect(box).toHaveValue('/')
  await box.press('Escape')
  await expect(list).toBeHidden()
  await page.context().close()
})

test('a tap on a row inserts it on a phone', async ({ browser }) => {
  const { page, box, list } = await open(browser, 390, 844, true)
  await box.tap()
  await box.pressSequentially('/')
  await list.getByRole('option', { name: /\/model opus/ }).tap()
  await expect(box).toHaveValue('/model opus ')
  await expect(list).toBeHidden()
  await page.context().close()
})

const shots = process.env.MUXTOWER_SLASH_SHOTS
for (const [name, width, height, touch] of [
  ['390', 390, 844, true],
  ['desktop', 1280, 800, false],
] as const)
  for (const dark of [false, true])
    test(`screenshot ${name} ${dark ? 'dark' : 'light'}`, async ({ browser }) => {
      test.skip(!shots, 'MUXTOWER_SLASH_SHOTS unset')
      const { page, box, list } = await open(browser, width, height, touch, dark)
      await box.click()
      await box.pressSequentially('/')
      await expect(list).toBeVisible()
      await page.screenshot({ path: `${shots}/slash-${name}-${dark ? 'dark' : 'light'}.png` })
      await page.context().close()
    })
