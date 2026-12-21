import { expect, test, type Locator, type Page } from '@playwright/test'
import type { Session } from '../src/lib/api/types'
import { DEMO } from './demo'

// A session row's role and folder line (`FitLine`, the row's `PLACE_FIT`): a long worktree folder is cut
// before the role, nothing in the row runs past it, and a mouse resting on the cut folder shows it whole until
// it leaves. Real layout only a browser has: the fit logic itself is in `components/ui/fit-line.test.tsx`.

const FOLDER = 'acme-launch-plan-with-a-very-long-worktree-name'
const ROLE = 'tech lead'

type Clip = { hold: () => void; add: (fields: Partial<Session>) => void }

async function open(page: Page) {
  await page.goto(`${DEMO}?clip`)
  await page.getByRole('button', { name: 'List options' }).waitFor({ timeout: 20_000 })
  await page.evaluate(
    ({ folder, role }) => {
      const clip = (window as unknown as { muxtowerClip: Clip }).muxtowerClip
      clip.hold() // the demo's story moves nothing meanwhile
      const base = { project: 'acme/web', project_source: 'set', machine: 'build-box' } as const
      clip.add({ ...base, id: 'long-folder', name: 'Plan the launch', team_role: role, cwd: `/home/dev/code/${folder}` })
      clip.add({
        ...base,
        id: 'pinned-folder',
        name: 'Plan the launch (pinned)',
        team_role: role,
        cwd: `/home/dev/code/${folder}`,
        pinned: true,
      })
      clip.add({ ...base, id: 'no-role', name: 'Review the copy', team_role: null, cwd: `/home/dev/code/${folder}` })
      clip.add({ ...base, id: 'no-folder', name: 'Draft the notes', team_role: role, cwd: null })
      // A folder that fits once the role leaves it the line: the role is long here.
      clip.add({
        ...base,
        id: 'fits-alone',
        name: 'Check the pricing page',
        team_role: 'release coordinator for the web site and its docs',
        cwd: '/home/dev/code/acme-pricing-page',
      })
    },
    { folder: FOLDER, role: ROLE },
  )
  await page.evaluate(() => document.fonts.ready.then(() => undefined))
}

const row = (page: Page, id: string) => page.locator(`[data-row-link]:is([href$="/s/${id}"], [href*="/s/${id}?"])`).first()

/** How the row's place line is laid out: each field's text against its box (unrounded), and what runs past. */
function measure(link: Locator) {
  return link.evaluate((a) => {
    const line = a.querySelector<HTMLElement>('[data-row-line="place"]')!
    const field = (key: string) => {
      const box = line.querySelector<HTMLElement>(`[data-field="${key}"]`)
      if (!box) return null
      const text = box.querySelector<HTMLElement>('[data-fit-text]')!
      // Its text's own width beside the width it has, both unrounded (a range's box is snapped to whole pixels).
      const probe = text.cloneNode(true) as HTMLElement
      probe.style.cssText = 'position:absolute;visibility:hidden;width:max-content;max-width:none'
      text.parentElement!.appendChild(probe)
      const natural = parseFloat(getComputedStyle(probe).width)
      probe.remove()
      const shown = box.getBoundingClientRect()
      return {
        visible: getComputedStyle(box).display !== 'none' && shown.width > 0,
        cut: natural > parseFloat(getComputedStyle(text).width) + 0.01,
        width: shown.width,
        // Its laid-out width and the least it keeps (`folderLeast`, resolved to px), both unrounded.
        layout: parseFloat(getComputedStyle(box).width),
        least: parseFloat(getComputedStyle(box).minWidth) || 0,
        right: shown.right,
        text: text.textContent,
      }
    }
    const lineBox = line.getBoundingClientRect()
    return {
      role: field('role'),
      folder: field('folder'),
      lineRight: lineBox.right,
      rowRight: a.getBoundingClientRect().right,
      lineOverflow: line.scrollWidth - line.clientWidth,
      rowOverflow: a.scrollWidth - a.clientWidth,
      pageOverflow: document.documentElement.scrollWidth - innerWidth,
    }
  })
}

async function group(page: Page, name: string) {
  await page.getByRole('button', { name: 'List options' }).click()
  await page.getByRole('menuitemradio', { name, exact: true }).click()
  await expect(page.getByRole('menuitemradio', { name, exact: true })).toHaveCount(0)
}

for (const width of [320, 368, 1280]) {
  test(`${width}: a long folder gives way before the role, in every grouping, with nothing running past the row`, async ({ page }) => {
    test.setTimeout(60_000) // three groupings of four rows, on a shared machine
    await page.setViewportSize({ width, height: 900 })
    await open(page)
    for (const grouping of ['Project', 'Status', 'Role']) {
      await group(page, grouping)
      for (const id of ['long-folder', 'pinned-folder', 'no-role', 'no-folder']) {
        const link = row(page, id)
        await link.scrollIntoViewIfNeeded()
        await expect(link).toBeVisible()
        const m = await measure(link)
        const where = `${grouping} · ${id}`
        expect(m.role?.visible, `${where}: the role shows`).toBe(true)
        if (id === 'no-role') expect(m.role?.text).toBe('No role')
        else expect(m.role?.cut, `${where}: the role is whole`).toBe(false)
        if (id === 'no-folder') expect(m.folder, `${where}: no folder`).toBeNull()
        else {
          expect(m.folder?.visible, `${where}: the folder shows`).toBe(true)
          expect(m.folder?.cut, `${where}: the folder is cut`).toBe(true)
          expect(m.folder!.right, `${where}: the folder inside its line`).toBeLessThanOrEqual(m.lineRight + 0.5)
        }
        expect(m.lineRight, `${where}: the line inside its row`).toBeLessThanOrEqual(m.rowRight + 0.5)
        expect(m.lineOverflow, `${where}: nothing past the line`).toBeLessThanOrEqual(0)
        expect(m.rowOverflow, `${where}: nothing past the row`).toBeLessThanOrEqual(0)
        expect(m.pageOverflow, `${where}: no sideways scroll`).toBeLessThanOrEqual(0)
      }
    }
    if (width !== 320) await row(page, 'long-folder').screenshot({ path: test.info().outputPath(`row-${width}.png`) })
  })
}

for (const width of [368, 1280]) {
  test(`${width}: a mouse on a cut folder shows it whole, the role leaving meanwhile; leaving puts the row back`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await open(page)
    const link = row(page, 'fits-alone')
    await link.scrollIntoViewIfNeeded()
    const folder = link.locator('[data-field="folder"]')
    await expect.poll(async () => (await measure(link)).folder?.cut).toBe(true)
    await folder.hover()
    await expect(folder).toHaveAttribute('data-revealed', '')
    const shown = await measure(link)
    expect(shown.role?.visible, 'the role leaves').toBe(false)
    expect(shown.folder?.text, 'its whole path').toBe('~/code/acme-pricing-page')
    expect(shown.folder?.cut, 'the folder whole').toBe(false)
    expect(shown.lineOverflow).toBeLessThanOrEqual(0)
    expect(shown.pageOverflow).toBeLessThanOrEqual(0)
    await expect(page.getByRole('tooltip')).toHaveCount(0) // whole in the line: no tip besides
    await link.screenshot({ path: test.info().outputPath(`row-${width}-hover.png`) })
    await page.mouse.move(0, 0)
    await expect(folder).not.toHaveAttribute('data-revealed')
    const back = await measure(link)
    expect(back.role?.visible).toBe(true)
    expect(back.folder?.cut).toBe(true)
    // The role here is long enough to be cut at every width: it gives way only once the folder is at its least
    // (its first characters kept, `folderLeast`), never before.
    expect(back.role?.cut, 'the long role is cut').toBe(true)
    expect(Math.abs(back.folder!.layout - back.folder!.least), 'a cut role: the folder at its least').toBeLessThanOrEqual(0.5)
  })
}

test('a folder too long even for the line to itself shows as much as fits, and its whole name in a tip', async ({ page }) => {
  await page.setViewportSize({ width: 368, height: 900 })
  await open(page)
  const link = row(page, 'long-folder')
  await link.scrollIntoViewIfNeeded()
  const folder = link.locator('[data-field="folder"]')
  const before = (await measure(link)).folder!.width
  await folder.hover()
  await expect(folder).toHaveAttribute('data-revealed', '')
  const shown = await measure(link)
  expect(shown.role?.visible).toBe(false)
  expect(shown.folder!.width, 'wider than it was').toBeGreaterThan(before)
  expect(shown.lineOverflow).toBeLessThanOrEqual(0)
  await expect(page.getByRole('tooltip')).toHaveText(`~/code/${FOLDER}`)
  await page.screenshot({
    path: test.info().outputPath('row-368-hover-tip.png'),
    clip: (await link.boundingBox())! && { ...(await link.boundingBox())!, height: (await link.boundingBox())!.height + 40 },
  })
  await page.mouse.move(0, 0)
  await expect(page.getByRole('tooltip')).toHaveCount(0)
  await expect(folder).not.toHaveAttribute('data-revealed')
})
