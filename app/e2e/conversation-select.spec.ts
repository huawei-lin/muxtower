// Selecting in a conversation, as only a real browser's hit-testing shows it, on the demo's made-up hub:
// a drag that runs past the conversation's left edge stays in it (never takes the session list beside it:
// `useContainSelection`), a drag down across the gaps between messages grows steadily (never jumps to the
// conversation's end and back: `VirtualRows`' rows reach over their gaps), and a triple click on the last line
// selects that line and brings up the selection's buttons (its paragraph once ran into the message box).
import { expect, test, type Page } from '@playwright/test'
import { DEMO } from './demo'

const LAST = 'Cut to 140 words, opening with the free tier.'

async function open(page: Page, width: number) {
  await page.setViewportSize({ width, height: 840 })
  await page.goto(`${DEMO}#/d/demo/s/plan-launch`)
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log.getByText(LAST)).toBeVisible({ timeout: 20_000 }) // a cold dev server's first page
  return log
}

/** The selection's text, and whether both of its ends are inside the conversation. */
const selection = (page: Page) =>
  page.evaluate(() => {
    const s = document.getSelection()!
    const log = document.querySelector('[role="log"][aria-label="Conversation"]')!
    const inside = (n: Node | null) => !!n && log.contains(n)
    return { text: s.toString(), contained: inside(s.anchorNode) && inside(s.focusNode) }
  })

test('a drag past the conversation’s left edge never selects the session list', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  const log = await open(page, 1440)
  const list = page.locator('section[aria-label="Sessions"]')
  await expect(list.getByText('web roadmap')).toBeVisible()
  const edge = (await log.boundingBox())!.x
  const line = (await log.getByText('The page reads prices from the API now').boundingBox())!
  const y = line.y + line.height / 2
  await page.mouse.move(line.x + 200, y)
  await page.mouse.down()
  await page.mouse.move(line.x + 100, y, { steps: 4 })
  await page.mouse.move(edge - 20, y, { steps: 40 }) // past the edge, through its padding, over the list
  await page.mouse.move(edge - 200, y - 120, { steps: 6 }) // on over the list, up and away
  await page.mouse.up()
  const { text, contained } = await selection(page)
  expect(contained).toBe(true)
  expect(text).toContain('The page reads prices from th')
  for (const listed of ['web roadmap', 'All sessions', 'Which chart library']) expect(text).not.toContain(listed)
  // Copied as ever.
  await page.keyboard.press('ControlOrMeta+c')
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(text)
  // Let go, the list is selectable again on its own.
  expect(await page.evaluate(() => document.documentElement.hasAttribute('data-selecting'))).toBe(false)
  const title = (await list.getByText('All sessions').boundingBox())!
  await page.mouse.dblclick(title.x + 5, title.y + title.height / 2)
  expect((await page.evaluate(() => document.getSelection()!.toString())).trim()).toBe('All')
})

test('a drag down across messages grows steadily, never jumping to the end', async ({ page }) => {
  const log = await open(page, 1440)
  const from = (await log.getByText('Only the regional price table').boundingBox())!
  const x = from.x + 300 // right of short lines and left of the owner's bubbles: over the gaps between rows too
  await page.mouse.move(from.x + 100, from.y + 5)
  await page.mouse.down()
  const lengths: number[] = []
  for (let y = from.y + 5; y < from.y + 380; y += 4) {
    await page.mouse.move(x, y)
    lengths.push(await page.evaluate(() => document.getSelection()!.toString().length))
  }
  await page.mouse.up()
  expect(lengths.at(-1)).toBeGreaterThan(lengths[0]!)
  for (let i = 1; i < lengths.length; i++) expect(lengths[i], `step ${i}: ${lengths.join(',')}`).toBeGreaterThanOrEqual(lengths[i - 1]!)
})

for (const width of [1440, 368]) {
  test(`a triple click on the last line selects it and shows its buttons at ${width}`, async ({ page }) => {
    const log = await open(page, width)
    const last = (await log.getByText(LAST).boundingBox())!
    await page.mouse.click(last.x + 20, last.y + last.height / 2, { clickCount: 3 })
    await expect(page.getByRole('button', { name: 'Reply', exact: true })).toBeVisible()
    const { text, contained } = await selection(page)
    expect(contained).toBe(true)
    expect(text.trim()).toBe(LAST)
  })
}
