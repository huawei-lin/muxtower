import { expect, test, type Page } from '@playwright/test'
import { DEMO } from './demo'

// A slash command runs in the agent's CLI, which records it as no prompt (the demo, as Codex and Claude Code's
// local commands). Where the session confirms a typed message's Enter (`submit_checked`), it leaves the
// conversation's end once delivered, never said "Not delivered"; elsewhere only the conversation can tell, so it is
// waited for as any message. An ordinary message is still shown until its prompt is in the conversation.

async function open(page: Page, session: string) {
  await page.clock.install()
  await page.setViewportSize({ width: 1280, height: 840 })
  await page.goto(`${DEMO}#/d/demo/s/${session}`)
  const box = page.getByPlaceholder('Message the agent')
  await expect(box).toBeVisible({ timeout: 30000 })
  const conversation = page.getByRole('radio', { name: 'Conversation' })
  if (await conversation.count()) await conversation.click()
  const log = page.getByRole('log', { name: 'Conversation' })
  await expect(log).toBeVisible()
  const send = async (text: string) => {
    await box.fill(text)
    await page.locator('[data-component="composer"]').getByRole('button', { name: 'Send', exact: true }).click()
    await expect(box).toHaveValue('')
  }
  return { log, send }
}

test('a delivered slash command leaves no "not sent" bubble where its Enter is confirmed', async ({ page }) => {
  const { log, send } = await open(page, 'laptop~infra') // a Claude Code pane: submit checked
  await send('/compact')
  await page.clock.fastForward(15_000) // past the wait after which a message the conversation lacks is not delivered
  await expect(log.getByText('Not delivered')).toHaveCount(0)
  await expect(log.getByText('/compact', { exact: true })).toHaveCount(0) // nor added to the conversation

  await send('Which section first?')
  await page.clock.fastForward(3_000)
  await expect(log.getByText('Which section first?', { exact: true })).toBeVisible()
  await expect(log.getByText('Not delivered')).toHaveCount(0)
})

test('without a submit check, a slash command the conversation lacks is still said not delivered', async ({ page }) => {
  const { log, send } = await open(page, 'plan-launch') // its capabilities say no submit check
  await send('/compact')
  await page.clock.fastForward(15_000)
  await expect(log.getByText('Not delivered')).toBeVisible()
  await expect(log.getByRole('button', { name: 'Resend' })).toBeVisible()
})
