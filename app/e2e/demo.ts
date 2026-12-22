import { expect, test, type Browser, type BrowserContextOptions, type Locator, type Page } from '@playwright/test'
import { READY_ATTRIBUTE } from '../src/lib/use-ready-mark'

// Where the demo build is served for this run: playwright.config.ts picks the port (a free pair, or
// MUXTOWER_E2E_PORT) and passes it on through the environment. No fixed fallback: a spec run without the
// config would test whatever else answers on that port.
const demo = process.env.MUXTOWER_E2E_DEMO
if (!demo) throw new Error('MUXTOWER_E2E_DEMO is unset: run the e2e suite through playwright.config.ts')

/** The demo app's base URL, ending in "/". Not exported: a spec opens the demo through `openDemo`, never by a
 *  raw `goto` of its own (`long-session.spec.ts`, opt-in and able to target another build, reads the
 *  environment itself). */
const DEMO: string = demo

/**
 * How long a page of the demo may take to be first drawn. The demo is Vite's dev server: a page's first load
 * makes it transform the app's whole module graph on demand, and every worker loads one at once, beside
 * whatever else the machine runs. Measured from the goto to the mark, the whole app suite beside `make check`
 * (2026-12, 169 pages): a median of 5.5 s, 9.7 s at the worst, so Playwright's default 5 s first wait timed out
 * now and then; 30 s is three times the worst seen, the most any spec waited by hand. A page that never comes
 * up still fails, named, inside the test's own timeout plus this.
 */
export const COLD_LOAD_MS = 30_000

/** A wait for something the dev server first has to load. Adds exactly its length to the test's timeout: the load is
 *  not the test's own work, whose budget stays as it was. No timeout (0: `--debug`, `PWDEBUG`, `--timeout=0`)
 *  stays none. */
async function coldLoad(wait: (timeout: number) => Promise<unknown>) {
  const info = test.info()
  const budget = info.timeout
  if (budget) info.setTimeout(budget + COLD_LOAD_MS) // room for the wait, however much of its budget the body has used
  const start = Date.now()
  await wait(COLD_LOAD_MS)
  if (budget) info.setTimeout(budget + (Date.now() - start)) // then only what the wait took
}

/** Until the page in it is drawn: the shell with the hub's first sessions in (`useReadyMark`, `<html
 *  data-app-ready>`). Also after a `page.reload()`. */
export const demoReady = (page: Page) =>
  coldLoad((timeout) => page.locator(`html[${READY_ATTRIBUTE}]`).waitFor({ state: 'attached', timeout }))

/** Until a page of the app that the test first moves to from another (a session opened from the list) is drawn, told by
 *  something of its own. Each route's page is a chunk of its own, which the dev server transforms when it is first
 *  asked for: a cold load as the app's own is, though the address has changed already. */
export const routeDrawn = (its: Locator) => coldLoad((timeout) => expect(its).toBeVisible({ timeout }))

/**
 * Opens the demo at `path` (what follows its base URL: `?clip&queued=web-app#/d/demo/s/web-app`, a bare
 * `#/settings/voice`, or '' for the list) and waits for its first paint (`demoReady`), with the cold load's
 * timeout. After it, every assertion keeps Playwright's default timeout. Given a browser, the page is a new
 * context's, made with `context` (a viewport, `hasTouch` and `isMobile` for a phone). A path that changes only
 * the hash of the page's current URL navigates within the document: the mark is already there, so it returns
 * at once. Every spec opens the demo so, never with its own `goto` and a long first wait.
 */
export async function openDemo(target: Page, path?: string): Promise<Page>
export async function openDemo(target: Browser, path?: string, context?: BrowserContextOptions): Promise<Page>
export async function openDemo(target: Page | Browser, path = '', context?: BrowserContextOptions): Promise<Page> {
  const page = 'goto' in target ? target : await (await target.newContext(context)).newPage()
  await page.goto(`${DEMO}${path}`)
  await demoReady(page)
  return page
}
