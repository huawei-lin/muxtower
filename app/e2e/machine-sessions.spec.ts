// Daemons › Machines: each machine counts the sessions it has and, apart, those archived (kept by the hundred
// on a machine, they would drown the count). On the demo's made-up hub and laptop, both of which keep some.
import { expect, test } from '@playwright/test'
import { DEMO } from './demo'

test.setTimeout(60_000) // a cold dev server

test('each machine row says its sessions, then its archived ones apart', async ({ page }) => {
  await page.goto(`${DEMO}#/daemons`)
  const fold = page.getByRole('button', { name: 'build-box: show its machines and devices' })
  await expect(fold).toBeVisible({ timeout: 20_000 })
  await fold.click() // folded at first: opened once, never toggled again
  const machines = page.getByRole('region', { name: 'Machines' }).getByRole('listitem')
  await expect(machines).toHaveCount(2)
  for (const row of await machines.all()) await expect(row).toContainText(/\d+ sessions? · \d+ archived/)
})
