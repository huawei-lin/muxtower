import { expect, type Page } from '@playwright/test'

/**
 * The open session's message box, shown. Each spec says its scene: `prompt` when the session waits on its
 * agent's prompt, docked in the box's place (`DockedPrompt`), which Reply puts aside, as the owner would; or
 * not, when the box must show at once with no prompt docked. The page opened (`openDemo`) first.
 */
export async function messageBox(page: Page, { prompt }: { prompt: boolean }) {
  const box = page.getByPlaceholder('Message the agent')
  const docked = page.getByRole('region', { name: 'Needs you' })
  if (prompt) {
    await expect(docked).toBeVisible()
    await docked.getByRole('button', { name: 'Reply', exact: true }).click()
  } else await expect(docked).toHaveCount(0)
  await expect(box).toBeVisible()
  return box
}
