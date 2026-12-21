import { expect, type Page } from '@playwright/test'

/**
 * The open session's message box, shown. A session waiting on its agent's prompt has the prompt docked in the
 * box's place (`DockedPrompt`): Reply brings the box back, as the owner would. Waits for one or the other first,
 * the page opened (`openDemo`).
 */
export async function messageBox(page: Page) {
  const box = page.getByPlaceholder('Message the agent')
  const prompt = page.getByRole('region', { name: 'Needs you' })
  await expect(box.or(prompt).first()).toBeVisible()
  if (await prompt.isVisible()) await prompt.getByRole('button', { name: 'Reply', exact: true }).click()
  await expect(box).toBeVisible()
  return box
}
