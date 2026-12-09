// An open conversation catches up by itself after the hub restarts: the app connects again at once and
// subscribes again, which the hub, not knowing the session yet, refuses (an error frame, no subscription);
// the conversation read again then fails too. With nothing done after that (no leaving and coming back),
// a message sent must show, once, with the agent's reply after it. On the demo's 400-item conversation;
// `?restart` gives the page `muxtowerRestart(ms)` (`src/demo/install.ts`).
import { expect, test } from '@playwright/test'
import { DEMO } from './demo'

test('a conversation open while the hub restarts shows what is sent after, once, without leaving it', async ({ page }) => {
  await page.goto(`${DEMO}?long=400&restart#/d/demo/s/plan-launch`)
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log).toBeVisible({ timeout: 20_000 })
  const box = page.getByPlaceholder('Message the agent')
  await expect(box).toBeVisible()

  await page.evaluate(() => (window as unknown as { muxtowerRestart: (ms: number) => void }).muxtowerRestart(3000))
  type Restarting = { muxtowerRestarting: () => { restarting: boolean; connected: boolean } }
  const restarting = () => page.evaluate(() => (window as unknown as Restarting).muxtowerRestarting())
  // Connected again (the stream's first retry is a second later) while the hub still knew nothing; then it does.
  await expect.poll(restarting).toEqual({ restarting: true, connected: true })
  await expect.poll(restarting, { timeout: 10_000 }).toEqual({ restarting: false, connected: true })

  await box.fill('ship it now')
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  // Shown at once, faded, until the conversation has it; then it is the conversation's, with the reply after.
  const sent = log.getByText('ship it now', { exact: true })
  await expect(sent).toHaveCount(1)
  await expect(log.locator('[data-outgoing]')).toHaveCount(0, { timeout: 15_000 })
  await expect(sent).toHaveCount(1)
  await expect(log.getByText('This is the demo, so nothing runs here', { exact: false }).last()).toBeVisible()
})
