import { expect, test, type Locator, type Page } from '@playwright/test'
import { DEMO } from './demo'

// A session row's folder among its siblings (`model/folder-split.ts`, `CutHead`): worktrees of one project share
// the start of their folder names, so a row cut for room drops that shared part first (an ellipsis in its place)
// and keeps in view at least the first characters of the part that tells it apart (`folderLeast`); a held finger
// or a mouse shows its whole path. Real layout and real touch only a browser has; the rules themselves are in
// `folder-split.test.ts` and `fit-line.test.tsx`.

const MAIN = 'acme-web'
const SIBLINGS = [
  { id: 'wt-main', name: 'Lead the launch', role: 'tech lead', folder: MAIN },
  { id: 'wt-logo', name: 'Draw the logo', role: 'logo prompt worker for the launch page', folder: 'acme-web-logo-prompt' },
  { id: 'wt-conv', name: 'Pick a conversation', role: 'conversation select worker', folder: 'acme-web-conv-select' },
  { id: 'wt-price', name: 'Check the pricing', role: 'pricing copy worker', folder: 'acme-web-pricing-copy' },
]
const KEEPS = 5 // FOLDER_KEEPS

type Clip = { hold: () => void; add: (fields: Record<string, unknown>) => void }

async function open(page: Page) {
  await page.goto(`${DEMO}?clip`)
  await page.getByRole('button', { name: 'List options' }).waitFor({ timeout: 20_000 })
  await page.evaluate((siblings) => {
    const clip = (window as unknown as { muxtowerClip: Clip }).muxtowerClip
    clip.hold() // the demo's story moves nothing meanwhile
    for (const s of siblings)
      clip.add({ id: s.id, name: s.name, team_role: s.role, project: 'acme/web', project_source: 'set', cwd: `/home/dev/code/${s.folder}` })
  }, SIBLINGS)
  await page.evaluate(() => document.fonts.ready.then(() => undefined))
}

const row = (page: Page, id: string) => page.locator(`[data-row-link]:is([href$="/s/${id}"], [href*="/s/${id}?"])`).first()
const folderOf = (link: Locator) => link.locator('[data-row-line="place"] [data-field="folder"]')

/** What the folder shows: whether its shared head is cut, and how many characters of its tail are in view
 *  (those that fit in the tail's box, with room for its ellipsis when it is cut), all unrounded. */
function shown(link: Locator) {
  return folderOf(link).evaluate((field) => {
    const natural = (el: HTMLElement) => {
      const probe = el.cloneNode(true) as HTMLElement
      probe.style.cssText = 'position:absolute;visibility:hidden;width:max-content;max-width:none;min-width:0'
      el.parentElement!.appendChild(probe)
      const w = parseFloat(getComputedStyle(probe).width)
      probe.remove()
      return w
    }
    const width = (el: HTMLElement) => parseFloat(getComputedStyle(el).width)
    const head = field.querySelector<HTMLElement>('[data-head]')
    const tail = field.querySelector<HTMLElement>('[data-tail]') ?? field.querySelector<HTMLElement>('[data-fit-text]')!
    const text = tail.textContent ?? ''
    const tailCut = natural(tail) > width(tail) + 0.01
    const dots = document.createElement('span')
    dots.textContent = '…'
    dots.style.cssText = 'position:absolute;visibility:hidden;white-space:pre'
    tail.appendChild(dots)
    const room = width(tail) - (tailCut ? dots.getBoundingClientRect().width : 0)
    dots.remove()
    const range = document.createRange()
    const node = tail.firstChild!
    let inView = 0
    for (let i = 1; i <= text.length; i++) {
      range.setStart(node, 0)
      range.setEnd(node, i)
      if (range.getBoundingClientRect().width <= room + 0.5) inView = i
    }
    return { tail: text, headCut: head ? natural(head) > width(head) + 0.01 : null, inView, revealed: field.hasAttribute('data-revealed') }
  })
}

async function checkRows(page: Page) {
  for (const s of SIBLINGS) {
    const link = row(page, s.id)
    await link.scrollIntoViewIfNeeded()
    await expect(folderOf(link)).toBeVisible()
    const m = await shown(link)
    if (s.folder === MAIN) {
      expect(m.headCut, `${s.id}: the main checkout has no shared head`).toBeNull()
      expect(m.tail).toBe(MAIN)
    } else {
      expect(m.tail, `${s.id}: the tail is what tells it apart`).toBe(s.folder.slice(`${MAIN}-`.length))
      expect(m.inView, `${s.id}: at least ${KEEPS} characters of it in view`).toBeGreaterThanOrEqual(Math.min(KEEPS, m.tail.length))
    }
  }
}

test.describe('a phone (touch)', () => {
  test.use({ viewport: { width: 368, height: 900 }, hasTouch: true, isMobile: true })

  test('368: each worktree shows the part that tells it apart, at least its first characters', async ({ page }) => {
    await open(page)
    await checkRows(page)
    // On a phone these long roles leave the folder at its least: its head is cut, an ellipsis in its place.
    expect((await shown(row(page, 'wt-logo'))).headCut).toBe(true)
  })

  test('368: a held finger shows the whole path for a while, and does not open the session', async ({ page }) => {
    await open(page)
    const link = row(page, 'wt-logo')
    await link.scrollIntoViewIfNeeded()
    const url = page.url()
    const box = (await folderOf(link).boundingBox())!
    const at = { x: box.x + box.width / 2, y: box.y + box.height / 2 }
    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [at] })
    await expect(folderOf(link)).toHaveAttribute('data-revealed', '') // after HOLD_MS, the finger still down
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await cdp.detach()
    await expect(folderOf(link).locator('[data-fit-text]')).toHaveText('~/code/acme-web-logo-prompt')
    await expect(link.locator('[data-field="role"]')).toBeHidden()
    expect(page.url(), 'the hold opened nothing').toBe(url)
    await link.screenshot({ path: test.info().outputPath('row-folder-368-held.png') })
    await expect(folderOf(link)).not.toHaveAttribute('data-revealed', '', { timeout: 5_000 }) // HELD_OPEN_MS later
    await expect(link.locator('[data-field="role"]')).toBeVisible()
  })
})

test('1280: each worktree shows the part that tells it apart; a mouse shows the whole path', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  await open(page)
  await checkRows(page)
  const link = row(page, 'wt-logo')
  await folderOf(link).hover()
  await expect(folderOf(link)).toHaveAttribute('data-revealed', '')
  await expect(folderOf(link).locator('[data-fit-text]')).toHaveText('~/code/acme-web-logo-prompt')
  await page.mouse.move(0, 0)
  await expect(folderOf(link)).not.toHaveAttribute('data-revealed')
  // The main checkout's name fits whole: a mouse on it shows the path in a tip alone, nothing in the line moving.
  const main = row(page, 'wt-main')
  await folderOf(main).hover()
  await expect(page.getByRole('tooltip')).toHaveText('~/code/acme-web')
  await expect(folderOf(main)).not.toHaveAttribute('data-revealed')
  await expect(main.locator('[data-field="role"]')).toBeVisible()
})
