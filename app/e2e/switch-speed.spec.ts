// How long a click takes to show: a session picked in the list, a chip (a click, the wheel, ]), a project
// in the sidebar. Measured on a production build of the demo (built here into a temporary folder and served
// as files, unless MUXTOWER_SWITCH_URL names one), as main-thread CPU time from a Chrome trace: from the task
// that took the click's first input event to the end of the paint that showed its result (the row marked and
// the new session's header, both; a chip marked and the list changed), every task in between counted. CPU
// time, not wall clock, and a median of several clicks: steady on a loaded machine.
//
// The guards (the default): a session switch in a crowded list (80 sessions), and a 400-item conversation
// opened (the demo's "Plan the launch", grown with `?long=400`), CPU ×1, each under BUDGET_MS.
//
// The full table (every interaction, 28 and 80 sessions, CPU ×1 and ×4), and a cold open (a page of its own
// loaded at "Plan the launch", 19 and 400 items, to the paint showing its header and last item; a desktop's
// screen, or a phone's with MUXTOWER_SWITCH_COLD_PHONE=1):
//   MUXTOWER_SWITCH_REPORT=1 npx playwright test switch-speed
// Which components: a profiling build (React's profiling build, unminified) and a call tree from CPU samples:
//   MUXTOWER_SWITCH_REPORT=1 MUXTOWER_SWITCH_PROFILE=1 npx playwright test switch-speed
import { execFileSync } from 'node:child_process'
import { createReadStream, existsSync, mkdtempSync, rmSync, statSync } from 'node:fs'
import { createServer, type Server } from 'node:http'
import { cpus, tmpdir } from 'node:os'
import { extname, join } from 'node:path'
import { expect, test, type Browser, type Locator, type Page } from '@playwright/test'
import { callTree, interactions, load, startTrace, type Interaction, type Load } from './trace-cpu'

/** The guard's budget (ms of main-thread CPU, CPU ×1, 80 sessions, median of the clicks): about twice what
 *  a switch costs now (30-33 ms on the 8-core machine it was measured on, 2026-11), under the 75-102 ms it
 *  cost while every row drew again on each navigation. A shared machine's load can raise CPU time itself
 *  (cores shared with other work), so the margin is not tighter. */
const BUDGET_MS = 65

/** A cold open's budgets (a phone's screen, CPU ×4, median of the opens), from main-thread CPU in a trace.
 *  The guard is its longest task, what holds a phone's page still. Measured (2026-12), longest task / CPU to
 *  the paint showing its header and last item:
 *  - the 4-core machine it was made on: 270-285 / 1320-1470 ms (the longest, the app's script evaluating, not
 *    a render); 690-730 / 2000-2040 ms while the shut drawers' list and sidebar were drawn with the session in
 *    one task;
 *  - GitHub's 4-core runner: 209 / 995 ms, about 0.77 of the first, so about 545 ms for the old drawing.
 *  450 ms leaves about 2.15× the runner's longest and 1.65× the first machine's, and the old drawing fails on
 *  both. The CPU is a backstop against a gross regression only (about 2× the first machine, 2.8× the runner).
 *  The test prints both, with the machine's cores. */
const COLD_TASK_BUDGET_MS = 450
const COLD_BUDGET_MS = 2800

const REPORT = !!process.env.MUXTOWER_SWITCH_REPORT
const PROFILE = !!process.env.MUXTOWER_SWITCH_PROFILE
const SIZES = (process.env.MUXTOWER_SWITCH_SESSIONS ?? (REPORT ? '0,80' : '80')).split(',').map(Number)
const CPUS = (process.env.MUXTOWER_SWITCH_CPU ?? (REPORT ? '1,4' : '1')).split(',').map(Number)
const CLICKS = Number(process.env.MUXTOWER_SWITCH_CLICKS ?? 9)
/** Conversation sizes a cold open is reported at (0: the demo's own 19 items). */
const COLD_LONG = (process.env.MUXTOWER_SWITCH_COLD_LONG ?? '0,400').split(',').map(Number)

let server: Server | undefined
let dir: string | undefined
let base = process.env.MUXTOWER_SWITCH_URL ?? ''

const TYPES: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.png': 'image/png',
  '.json': 'application/json',
  '.wasm': 'application/wasm',
}

test.beforeAll(async () => {
  if (base) return
  test.setTimeout(180_000)
  dir = mkdtempSync(join(tmpdir(), 'muxtower-switch-'))
  execFileSync('npx', ['vite', 'build', '--mode', 'demo', '--outDir', dir, '--emptyOutDir', '--logLevel', 'warn'], {
    stdio: 'inherit',
    env: { ...process.env, MUXTOWER_BASE: '/', ...(PROFILE ? { MUXTOWER_PROFILE: '1' } : {}) },
  })
  const root = dir
  server = createServer((req, res) => {
    const path = decodeURIComponent(new URL(req.url ?? '/', 'http://x').pathname)
    let file = join(root, path)
    if (!file.startsWith(root) || !existsSync(file) || statSync(file).isDirectory()) file = join(root, 'index.html')
    res.writeHead(200, { 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' })
    createReadStream(file).pipe(res)
  })
  await new Promise<void>((resolve) => server!.listen(0, '127.0.0.1', resolve))
  const address = server.address()
  base = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}/`
})

// A worker may come back to this file for its other test after this ran (fullyParallel): it then builds and
// serves again, not at the closed server's address.
test.afterAll(async () => {
  if (!server) return
  await new Promise<void>((resolve) => server!.close(() => resolve()))
  if (dir) rmSync(dir, { recursive: true, force: true })
  server = undefined
  dir = undefined
  base = ''
})

/** A result to wait for in the page: each condition true at once. `changed`: the list's rows differ from
 *  when it was set (which rows, how many). */
type Condition = { sel: string; text?: string; textStarts?: string } | { changed: string }

/** Installed before the app: `__expectResult(conditions)` marks `result` in the trace (`performance.mark`)
 *  as soon as a DOM change makes every condition true, from a MutationObserver (run in the task that
 *  changed the DOM, so the mark sits in the task that committed it). */
function installResultWatch() {
  const w = window as unknown as Record<string, unknown>
  const signature = (sel: string) => {
    const rows = [...document.querySelectorAll(sel)]
    const id = (el: Element | undefined) => (el ? `${el.getAttribute('href') ?? ''}=${el.textContent ?? ''}` : '')
    return `${rows.length}:${id(rows[0])}:${id(rows.at(-1))}`
  }
  let observer: MutationObserver | undefined
  w.__expectResult = (conditions: ({ sel: string; text?: string; textStarts?: string } | { changed: string })[]) => {
    observer?.disconnect()
    w.__resultAt = 0
    w.__conditionAt = conditions.map(() => 0)
    const before = conditions.map((c) => ('changed' in c ? signature(c.changed) : ''))
    const holds = (c: (typeof conditions)[number], i: number) => {
      if ('changed' in c) return signature(c.changed) !== before[i]
      return [...document.querySelectorAll(c.sel)].some(
        (el) =>
          (c.text === undefined || el.textContent === c.text) && (c.textStarts === undefined || el.textContent?.startsWith(c.textStarts)),
      )
    }
    observer = new MutationObserver(() => {
      const at = w.__conditionAt as number[]
      conditions.forEach((c, i) => {
        if (!at[i] && holds(c, i)) at[i] = performance.now()
      })
      if (at.every(Boolean)) {
        performance.mark('result')
        w.__resultAt = performance.now()
        observer?.disconnect()
      }
    })
    observer.observe(document, { subtree: true, childList: true, attributes: true, characterData: true })
  }
  // Event Timing: each interaction's longest event.
  const seen = new Map<number, number>()
  w.__interactions = seen
  new PerformanceObserver((list) => {
    for (const e of list.getEntries() as PerformanceEventTiming[])
      if (e.interactionId) seen.set(e.interactionId, Math.max(seen.get(e.interactionId) ?? 0, e.duration))
  }).observe({ type: 'event', buffered: true, durationThreshold: 16 } as PerformanceObserverInit)
}

/** The profiling build's commits, read through a stand-in for React DevTools' hook: each component's own
 *  render time (`selfBaseDuration` of every fiber that rendered), summed by name. */
function installReactProfile() {
  const w = window as unknown as Record<string, unknown>
  const byName = new Map<string, { ms: number; n: number }>()
  w.__renders = byName
  let lastCommit = 0
  // Why these drew (a profiling run): mounted, new props (which), or which hook's state changed (by its
  // place in the component, counting every hook).
  const WHY = [
    'SessionsLayout',
    'RootLayout',
    'SessionsNav',
    'SessionView',
    'ProjectChips',
    'DeviceTree',
    'SessionList',
    'Palette',
    'QuickAdd',
    'ConversationView',
  ]
  const causes = new Map<string, number>()
  w.__causes = causes
  type Hook = { memoizedState: unknown; queue: unknown; next: Hook | null }
  const whyRendered = (f: Fiber): string => {
    const old = f.alternate
    if (!old) return 'mount'
    if (f.memoizedProps !== old.memoizedProps) {
      const a = (old.memoizedProps ?? {}) as Record<string, unknown>
      const b = (f.memoizedProps ?? {}) as Record<string, unknown>
      const keys = [...new Set([...Object.keys(a), ...Object.keys(b)])].filter((k) => a[k] !== b[k])
      return `props ${keys.join(',') || '(same values)'}`
    }
    // State, reducers and stores (a hook with an update queue): memos and effects are new at each render.
    const changed: number[] = []
    let h = f.memoizedState as Hook | null
    let g = old.memoizedState as Hook | null
    for (let i = 0; h && g; i++, h = h.next, g = g.next) if (h.queue && h.memoizedState !== g.memoizedState) changed.push(i)
    return changed.length ? `hooks ${changed.join(',')}` : 'context or parent'
  }
  const renderers = new Map<number, unknown>()
  type Fiber = {
    child: Fiber | null
    sibling: Fiber | null
    flags: number
    selfBaseDuration?: number
    alternate: Fiber | null
    memoizedProps: unknown
    memoizedState: unknown
    actualDuration?: number
    actualStartTime?: number
    type: { name?: string; displayName?: string; render?: { name?: string }; type?: { name?: string } } | string | null
    tag: number
  }
  const nameOf = (f: Fiber) => {
    const t = f.type
    if (!t || typeof t === 'string') return null
    return t.displayName || t.name || t.render?.name || t.type?.name || null
  }
  w.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    supportsFiber: true,
    renderers,
    inject(renderer: unknown) {
      renderers.set(1, renderer)
      return 1
    },
    checkDCE() {},
    onScheduleFiberRoot() {},
    onCommitFiberUnmount() {},
    onPostCommitFiberRoot() {},
    onCommitFiberRoot(_: number, root: { current: Fiber }) {
      const since = lastCommit
      lastCommit = performance.now()
      if (!w.__profiling) return
      // Each commit: when, and what it drew (a cold open's profile prints them).
      const commit = { at: Math.round(lastCommit), ms: 0, top: new Map<string, number>() }
      ;((w.__commits ??= []) as (typeof commit)[]).push(commit)
      const stack: Fiber[] = [root.current]
      while (stack.length) {
        const f = stack.pop()!
        const name = nameOf(f)
        // Rendered in this commit's render (not a subtree it skipped, whose fibers keep their old flags).
        if (name && f.flags & 1 && f.selfBaseDuration && (f.actualStartTime ?? -1) >= since) {
          // Only what a step drew before its result showed (the click's way to its paint).
          if (w.__resultAt) {
            if (f.sibling) stack.push(f.sibling)
            if (f.child) stack.push(f.child)
            continue
          }
          const e = byName.get(name) ?? { ms: 0, n: 0 }
          e.ms += f.selfBaseDuration
          e.n++
          byName.set(name, e)
          commit.ms += f.selfBaseDuration
          commit.top.set(name, (commit.top.get(name) ?? 0) + f.selfBaseDuration)
          if (WHY.includes(name)) {
            const why = whyRendered(f)
            const k = `${name} ← ${why}`
            causes.set(k, (causes.get(k) ?? 0) + 1)
            commit.top.set(`[${k}]`, 0)
          }
        }
        if (f.sibling) stack.push(f.sibling)
        if (f.child) stack.push(f.child)
      }
    },
  }
}

const list = (page: Page) => page.locator('section[aria-label="Sessions"]')
const chips = (page: Page) => page.getByRole('navigation', { name: 'Projects' })
const sidebar = (page: Page) => page.locator('aside[aria-label="Navigation"]')

interface Measured {
  name: string
  runs: Interaction[]
  eventTiming: number[]
  /** When each condition held, after the click (ms, wall clock, from before Playwright's click: which came
   *  first). */
  order: number[][]
}

type Step = { act: () => Promise<unknown>; conditions: Condition[] } | null

/** One kind of interaction: how to make its `i`-th step on a page, and the input events that start it. */
interface Kind {
  name: string
  step: (page: Page, i: number) => Promise<Step>
  anchor?: string
  inputs?: string[]
}

/** One step, in a trace of its own: set the result to wait for, act, wait for it and what it set off. */
async function once(page: Page, kind: Kind, i: number, into: Measured, tree: Map<string, number>) {
  const step = await kind.step(page, i)
  if (!step) return
  await page.evaluate((c) => (window as unknown as { __expectResult: (c: unknown) => void }).__expectResult(c), step.conditions)
  const known = await page.evaluate(() => [...(window as unknown as { __interactions: Map<number, number> }).__interactions.keys()])
  const cdp = await page.context().newCDPSession(page)
  const stop = await startTrace(cdp, PROFILE)
  const t0 = await page.evaluate(() => performance.now())
  await step.act()
  await page
    .waitForFunction(() => (window as unknown as { __resultAt: number }).__resultAt > 0, null, { timeout: 5000 })
    .catch(() => console.log(`${kind.name}: no result after step ${i}`))
  await page.waitForTimeout(700) // what the click set off, and the Event Timing entry
  const events = await stop()
  await cdp.detach()
  const got = await page.evaluate(
    ([seen, t]) => {
      const w = window as unknown as { __interactions: Map<number, number>; __conditionAt: number[] }
      const fresh = [...w.__interactions].filter(([id]) => !seen.includes(id)).map(([, ms]) => ms)
      return { et: fresh.length ? Math.max(...fresh) : -1, at: w.__conditionAt.map((x) => Math.round(x ? x - t : -1)) }
    },
    [known, t0] as const,
  )
  const [run] = interactions(events, {
    anchor: kind.anchor ?? 'click',
    inputs: kind.inputs ?? ['pointerdown', 'mousedown'],
    resultMark: 'result',
  })
  if (!run) return
  into.runs.push(run)
  into.eventTiming.push(got.et)
  into.order.push(got.at)
  if (PROFILE) for (const [fn, ms] of callTree(events, [run.span])) tree.set(fn, (tree.get(fn) ?? 0) + ms)
}

/** `n` steps of `kind` on each page, taken in turn (a step on the first, then on the second…): pages
 *  measured side by side see the machine's load alike. */
async function measure(pages: Page[], kind: Kind, n: number): Promise<Measured[]> {
  const out = pages.map((): Measured => ({ name: kind.name, runs: [], eventTiming: [], order: [] }))
  const trees = pages.map(() => new Map<string, number>())
  for (let i = 0; i < n; i++) for (const [k, page] of pages.entries()) await once(page, kind, i, out[k]!, trees[k]!)
  if (PROFILE)
    trees.forEach((tree, k) => {
      const runs = out[k]!.runs.length || 1
      console.log(`\n${LABELS[k]} ${kind.name}: call tree (inclusive ms per step, click to paint)`)
      const sorted = [...tree].sort((a, b) => b[1] - a[1])
      const top = [
        ...sorted.filter(([fn]) => !fn.startsWith('self ')).slice(0, 60),
        ...sorted.filter(([fn]) => fn.startsWith('self ')).slice(0, 30),
      ]
      for (const [fn, ms] of top) console.log(`  ${(ms / runs).toFixed(1).padStart(7)}  ${fn}`)
    })
  return out
}

/** The `q` quantile (0.5: the median) of what was measured; -1 for nothing. */
const quantile = (xs: number[], q: number) => {
  const s = xs.filter((x) => x >= 0).sort((a, b) => a - b)
  return s.length ? s[Math.floor((s.length - 1) * q)]! : -1
}
const median = (xs: number[]) => quantile(xs, 0.5)

async function open(page: Page, url: string, sessions: number, cpu: number, long = 0) {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.addInitScript(installResultWatch)
  if (PROFILE) await page.addInitScript(installReactProfile)
  const query = new URLSearchParams({ ...(sessions ? { sessions: String(sessions) } : {}), ...(long ? { long: String(long) } : {}) })
  await page.goto(`${url}${query.size ? `?${query}` : ''}#/d/demo/s/web-app`)
  // web-app waits on a question: its prompt is docked where the message box is (the box kept, hidden, so the
  // `section:has(textarea)` the switches wait for still names the session's pane). Left as the owner finds
  // it: nothing is clicked, before or inside the timed switches.
  await expect(page.getByRole('region', { name: 'Needs you' })).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('section:has(textarea) header h1')).toBeVisible()
  await expect(list(page).locator('[data-row-link]').first()).toBeVisible()
  await page.waitForTimeout(1500)
  const cdp = await page.context().newCDPSession(page)
  if (cpu > 1) await cdp.send('Emulation.setCPUThrottlingRate', { rate: cpu })
}

/** A session switch: a click on another row (spread through the list), its row marked and its header shown. */
const sessionSwitch: Kind = {
  name: 'session switch',
  step: async (page, i) => {
    const rows = list(page).locator('[data-row-link]:visible')
    const count = await rows.count()
    const row: Locator = rows.nth((i * 7 + 3) % count)
    if ((await row.getAttribute('aria-current')) === 'page') return null
    const key = await row.evaluate((a) => a.closest('[data-row]')?.getAttribute('data-row') ?? '')
    // The session's name as its row says it (`data-row-name`): what its header's title must then say.
    const name = (await row.locator('[data-row-name]').textContent()) ?? ''
    if (!name) throw new Error(`row ${key} has no name to wait for`)
    await row.scrollIntoViewIfNeeded()
    return {
      act: () => row.click(),
      conditions: [{ sel: `[data-row="${key}"] [aria-current="page"]` }, { sel: 'section:has(textarea) header h1', text: name }],
    }
  },
}

/** Items in the long conversation the demo grows "Plan the launch" to (`?long=`; its own 19 below that). */
const LONG = Number(process.env.MUXTOWER_SWITCH_LONG ?? 400)
const LAST_SEQ = Math.max(LONG, 19)
const LONG_NAME = 'Plan the launch'

/** A long conversation opened: from another session, a click on "Plan the launch" (a conversation, no
 *  terminal), its header shown and its last item drawn. Each step first goes back to another session (not
 *  measured), so every click opens the conversation. */
const conversationOpen: Kind = {
  name: 'long conversation',
  step: async (page, i) => {
    const away = list(page)
      .locator('[data-row-link]:visible')
      .filter({ hasNotText: LONG_NAME })
      .nth(i % 3)
    await away.scrollIntoViewIfNeeded()
    await away.click()
    await expect(page.locator('section:has(textarea) header h1')).not.toHaveText(LONG_NAME)
    await page.waitForTimeout(400)
    const row = list(page).locator('[data-row-link]').filter({ hasText: LONG_NAME }).first()
    await row.scrollIntoViewIfNeeded()
    return {
      act: () => row.click(),
      conditions: [
        { sel: 'section:has(textarea) header h1', text: LONG_NAME },
        { sel: `[role="log"][aria-label="Conversation"] [data-seq="${LAST_SEQ}"]` },
      ],
    }
  },
}

const CHIPS = ['Product', 'Ops', 'PMs']
const ROWS = 'section[aria-label="Sessions"] [data-row-link]'

/** A chip clicked: it is marked and the list shows its sessions (and, beside it, its session opens). */
const chipClick: Kind = {
  name: 'chip click',
  step: async (page, i) => {
    const name = CHIPS[i % CHIPS.length]!
    const chip = chips(page).getByRole('link', { name: new RegExp(`^${name}`) })
    if ((await chip.getAttribute('data-current')) === 'true') return null
    return {
      act: () => chip.click(),
      conditions: [{ sel: 'nav[aria-label="Projects"] a[data-current="true"]', textStarts: name }, { changed: ROWS }],
    }
  },
}

/** A sideways wheel over the list: the next chip (forward to the end, then back). */
const wheelDirection = new WeakMap<Page, number>()
const chipWheel: Kind = {
  name: 'chip wheel',
  anchor: 'wheel',
  inputs: ['wheel'],
  step: async (page) => {
    const box = (await list(page).locator('[data-row-link]').first().boundingBox())!
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
    const links = chips(page).getByRole('link')
    const total = await links.count()
    const at = await links.evaluateAll((ls) => ls.findIndex((l) => l.getAttribute('data-current') === 'true'))
    let dir = wheelDirection.get(page) ?? 1
    if (at >= total - 1) dir = -1
    if (at === -1) dir = 1
    wheelDirection.set(page, dir)
    await page.waitForTimeout(400) // past the wheel gesture's rest
    return {
      act: () => page.mouse.wheel(120 * dir, 0),
      conditions: [{ changed: 'nav[aria-label="Projects"] a[data-current="true"]' }, { changed: ROWS }],
    }
  },
}

const PROJECTS = ['acme/docs', 'acme/mobile', 'labs/ml-pipeline', 'acme/web']

/** A project picked in the sidebar: marked there, and the list shows it. */
const sidebarProject: Kind = {
  name: 'sidebar project',
  step: async (page, i) => {
    const name = PROJECTS[i % PROJECTS.length]!
    const link = sidebar(page)
      .getByRole('link')
      .filter({ hasText: new RegExp(`^${name}`) })
      .first()
    if ((await link.count()) === 0 || (await link.getAttribute('data-current')) === 'true') return null
    return {
      act: () => link.click(),
      conditions: [{ sel: 'aside[aria-label="Navigation"] a[data-current="true"]', textStarts: name }, { changed: ROWS }],
    }
  },
}

/** A cold open: a page of its own (nothing cached) loaded at "Plan the launch", traced from before the
 *  navigation to the paint showing its header and its last item. `long`: grown to that many items; `phone`:
 *  on a phone's screen (390×844: the list and the sidebar are drawers, shut), else a desktop's. A profiling
 *  build adds to `tree` (its CPU samples) and `renders` (React render time by component). */
async function coldOpen(
  browser: Browser,
  url: string,
  cpu: number,
  {
    long = 0,
    phone = false,
    tree,
    renders,
  }: { long?: number; phone?: boolean; tree?: Map<string, number>; renders?: Map<string, { ms: number; n: number }> },
): Promise<Load> {
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.setViewportSize(phone ? { width: 390, height: 844 } : { width: 1440, height: 900 })
  await page.addInitScript(installResultWatch)
  if (PROFILE) await page.addInitScript(installReactProfile)
  if (PROFILE) await page.addInitScript(() => ((window as unknown as { __profiling: boolean }).__profiling = true))
  const last = Math.max(long, 19)
  const conditions: Condition[] = [
    { sel: 'section:has(textarea) header h1', text: LONG_NAME },
    { sel: `[role="log"][aria-label="Conversation"] [data-seq="${last}"]` },
  ]
  await page.addInitScript((c) => (window as unknown as { __expectResult: (c: unknown) => void }).__expectResult(c), conditions)
  const cdp = await context.newCDPSession(page)
  if (cpu > 1) await cdp.send('Emulation.setCPUThrottlingRate', { rate: cpu })
  const stop = await startTrace(cdp, PROFILE)
  await page.goto(`${url}${long ? `?long=${long}` : ''}#/d/demo/s/plan-launch`)
  await page
    .waitForFunction(() => (window as unknown as { __resultAt: number }).__resultAt > 0, null, { timeout: 60_000 })
    .catch(() => console.log('cold open: no result'))
  await page.waitForTimeout(500)
  const events = await stop()
  const got = load(events, 'result')
  if (tree) for (const [fn, ms] of callTree(events, [got.span])) tree.set(fn, (tree.get(fn) ?? 0) + ms)
  if (PROFILE && renders) {
    const top = await page.evaluate(() => [...(window as unknown as { __renders: Map<string, { ms: number; n: number }> }).__renders])
    for (const [name, { ms, n }] of top) {
      const e = renders.get(name) ?? { ms: 0, n: 0 }
      renders.set(name, { ms: e.ms + ms, n: e.n + n })
    }
    if (process.env.MUXTOWER_SWITCH_VERBOSE)
      for (const c of await page.evaluate(() =>
        ((window as unknown as { __commits?: { at: number; ms: number; top: Map<string, number> }[] }).__commits ?? []).map((c) => ({
          at: c.at,
          ms: Math.round(c.ms * 10) / 10,
          top: [...c.top]
            .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
            .filter(([n], i) => i < 12 || n.startsWith('['))
            .map(([n, ms]) => (n.startsWith('[') ? n : `${n} ${ms.toFixed(1)}`))
            .join(', '),
        })),
      ))
        if (c.ms >= 1) console.log(`    commit at ${c.at} ms: ${c.ms} ms (${c.top})`)
    const causes = await page.evaluate(() => [...(window as unknown as { __causes: Map<string, number> }).__causes])
    for (const [why, n] of causes) renders.set(`  why: ${why}`, { ms: 0, n: (renders.get(`  why: ${why}`)?.n ?? 0) + n })
  }
  await context.close()
  return got
}

const COLD_RUNS = Number(process.env.MUXTOWER_SWITCH_COLD_RUNS ?? 5)
/** The report's cold opens on a phone's screen, in place of a desktop's. */
const COLD_PHONE = !!process.env.MUXTOWER_SWITCH_COLD_PHONE

/** Cold opens on each target in turn, `n` each. */
async function measureCold(browser: Browser, cpu: number, long: number, n: number, phone = COLD_PHONE) {
  const urls = TARGETS.length ? TARGETS.map(([, u]) => u) : [base]
  const out = urls.map((): Load[] => [])
  const trees = urls.map(() => new Map<string, number>())
  const renders = urls.map(() => new Map<string, { ms: number; n: number }>())
  for (let i = 0; i < n; i++)
    for (const [k, url] of urls.entries())
      out[k]!.push(await coldOpen(browser, url, cpu, { long, phone, tree: PROFILE ? trees[k] : undefined, renders: renders[k] }))
  if (PROFILE)
    trees.forEach((tree, k) => {
      console.log(`\n${LABELS[k]} cold open ×${cpu}: React render time by component, open to result (ms per open, renders)`)
      const byMs = [...renders[k]!]
        .filter(([name]) => !name.startsWith(' '))
        .sort((a, b) => b[1].ms - a[1].ms)
        .slice(0, 40)
      for (const [name, { ms, n: c }] of byMs) console.log(`  ${(ms / n).toFixed(1).padStart(8)}  ${String(c / n).padStart(6)}  ${name}`)
      for (const [name, { n: c }] of [...renders[k]!].filter(([name]) => name.startsWith(' ')).sort((a, b) => b[1].n - a[1].n))
        console.log(`  ${String(c / n).padStart(6)} ${name}`)
      console.log(`\n${LABELS[k]} cold open ×${cpu}: call tree (inclusive ms per open)`)
      const sorted = [...tree].sort((a, b) => b[1] - a[1])
      for (const [fn, ms] of [
        ...sorted.filter(([fn]) => !fn.startsWith('self ')).slice(0, 60),
        ...sorted.filter(([fn]) => fn.startsWith('self ')).slice(0, 30),
      ])
        console.log(`  ${(ms / n).toFixed(1).padStart(7)}  ${fn}`)
    })
  return out
}

function printCold(label: string, cpu: number, long: number, r: Load[], phone = COLD_PHONE) {
  const kinds = [...new Set(r.flatMap((x) => Object.keys(x.kinds)))]
  console.log(
    [
      label,
      `cold open ${long || 19} items${phone ? ', phone' : ''}`,
      `×${cpu}`,
      `to paint ${median(r.map((x) => x.toPaint))} ms CPU (min ${quantile(
        r.map((x) => x.toPaint),
        0,
      )}, max ${quantile(
        r.map((x) => x.toPaint),
        1,
      )})`,
      `longest task ${median(r.map((x) => x.longest[0]))} (${r.map((x) => x.longest[1]).join(', ')})`,
      `result task ${median(r.map((x) => x.resultTask))}`,
      `wall ${median(r.map((x) => x.wallToPaint))}`,
      `[${kinds.map((k) => `${k} ${median(r.map((x) => x.kinds[k] ?? 0))}`).join(', ')}]`,
      `n=${r.length}${r.some((x) => x.missing) ? ` (${r.filter((x) => x.missing).length} without a result)` : ''}`,
    ].join(' | '),
  )
  if (process.env.MUXTOWER_SWITCH_VERBOSE)
    for (const x of r) console.log(`    long tasks: ${x.longTasks.map(([ms, w]) => `${ms} ${w}`).join('; ')}`)
}

function print(label: string, sessions: number, cpu: number, m: Measured) {
  const r = m.runs
  const paint = r.map((x) => x.toPaint)
  const kinds = [...new Set(r.flatMap((x) => Object.keys(x.kinds)))]
  const kindText = kinds.map((k) => `${k} ${median(r.map((x) => x.kinds[k] ?? 0))}`).join(', ')
  const longs = r.flatMap((x) => x.longTasks.map(([ms, what]) => `${ms} ${what}`))
  console.log(
    [
      `${label}`,
      `${sessions || 'demo'} sessions`,
      `×${cpu}`,
      m.name.padEnd(16),
      `to paint ${median(paint)} ms CPU (min ${quantile(paint, 0)}, p25 ${quantile(paint, 0.25)}, max ${quantile(paint, 1)}, first ${paint[0] ?? -1})`,
      `wall ${median(r.map((x) => x.wallToPaint))}`,
      `event timing ${median(m.eventTiming)}`,
      `all it set off ${median(r.map((x) => x.total))}`,
      `[${kindText}]`,
      `n=${r.length}${r.some((x) => x.missing) ? ` (${r.filter((x) => x.missing).length} without a result)` : ''}`,
    ].join(' | '),
  )
  if (process.env.MUXTOWER_SWITCH_VERBOSE) {
    console.log(`    conditions held at (ms after the click): ${m.order.map((o) => o.join('/')).join('  ')}`)
    if (longs.length) console.log(`    long tasks: ${longs.join('; ')}`)
    for (const x of r.slice(0, 3))
      console.log(
        `    tasks to paint: ${x.tasks
          .filter(([, cpu]) => cpu >= 1)
          .map(([at, cpu, what, marked]) => `+${at} ${cpu}ms ${what}${marked ? ' *' : ''}`)
          .join(', ')}`,
      )
  }
}

/** React render time by component over `run` (the profiling build), per page. */
async function reactProfile(pages: Page[], label: string, run: () => Promise<unknown>) {
  if (!PROFILE) return run()
  for (const page of pages)
    await page.evaluate(() => {
      const w = window as unknown as { __profiling: boolean; __renders: Map<string, unknown>; __causes: Map<string, number> }
      w.__renders.clear()
      w.__causes.clear()
      w.__profiling = true
    })
  await run()
  for (const [k, page] of pages.entries()) {
    const top = await page.evaluate(() => {
      const w = window as unknown as { __profiling: boolean; __renders: Map<string, { ms: number; n: number }> }
      w.__profiling = false
      return [...w.__renders].sort((a, b) => b[1].ms - a[1].ms).slice(0, 30)
    })
    console.log(`\n${LABELS[k]} ${label}: React render time by component, click to result (ms over all steps, renders)`)
    for (const [name, { ms, n }] of top) console.log(`  ${ms.toFixed(1).padStart(8)}  ${String(n).padStart(5)}  ${name}`)
    const causes = await page.evaluate(() => {
      const w = window as unknown as { __causes: Map<string, number> }
      const all = [...w.__causes].sort((a, b) => b[1] - a[1])
      w.__causes.clear()
      return all
    })
    console.log(`  why they drew:`)
    for (const [why, n] of causes) console.log(`  ${String(n).padStart(5)}  ${why}`)
  }
}

// MUXTOWER_SWITCH_URLS="before=http://…,after=http://…": several builds, measured side by side.
const TARGETS = (process.env.MUXTOWER_SWITCH_URLS ?? '')
  .split(',')
  .filter(Boolean)
  .map((t) => t.split('=') as [string, string])
const LABELS = TARGETS.length ? TARGETS.map(([l]) => l) : ['this build']

async function pagesFor(browser: Browser, sessions: number, cpu: number, long = 0): Promise<Page[]> {
  const urls = TARGETS.length ? TARGETS.map(([, u]) => u) : [base]
  const pages: Page[] = []
  for (const url of urls) {
    const page = await (await browser.newContext()).newPage()
    await open(page, url, sessions, cpu, long)
    pages.push(page)
  }
  return pages
}

if (REPORT) {
  for (const sessions of SIZES)
    for (const cpu of CPUS)
      test(`report: ${sessions || 'demo'} sessions, CPU ×${cpu}`, async ({ browser }) => {
        test.setTimeout(900_000)
        const pages = await pagesFor(browser, sessions, cpu)
        const tag = `${sessions || 'demo'} sessions ×${cpu}`
        const show = (ms: Measured[]) => ms.forEach((m, k) => print(LABELS[k]!, sessions, cpu, m))
        for (const kind of [sessionSwitch, chipClick, chipWheel]) {
          let m: Measured[] = []
          await reactProfile(pages, `${tag} ${kind.name}`, async () => (m = await measure(pages, kind, CLICKS)))
          show(m)
        }
        // Back to every project, from the chip row (the sidebar's projects pick within it).
        for (const page of pages) {
          const current = chips(page).locator('a[data-current="true"]')
          if (await current.count()) await current.click()
          await page.waitForTimeout(500)
        }
        let m: Measured[] = []
        await reactProfile(pages, `${tag} sidebar project`, async () => (m = await measure(pages, sidebarProject, CLICKS)))
        show(m)
        for (const page of pages) await page.context().close()
      })
  // A cold open: the page loaded at a conversation, nothing cached.
  for (const cpu of CPUS)
    for (const long of COLD_LONG)
      test(`report: cold open, ${long || 19} items, CPU ×${cpu}`, async ({ browser }) => {
        test.setTimeout(900_000)
        const r = await measureCold(browser, cpu, long, COLD_RUNS)
        r.forEach((x, k) => printCold(LABELS[k]!, cpu, long, x))
      })
  // A long conversation opened (pages of its own: the demo grows it only with `?long=`).
  for (const cpu of CPUS)
    test(`report: ${LONG}-item conversation, CPU ×${cpu}`, async ({ browser }) => {
      test.setTimeout(900_000)
      const pages = await pagesFor(browser, 0, cpu, LONG)
      let m: Measured[] = []
      await reactProfile(pages, `${LONG} items ×${cpu} long conversation`, async () => (m = await measure(pages, conversationOpen, CLICKS)))
      m.forEach((x, k) => print(LABELS[k]!, 0, cpu, x))
      for (const page of pages) await page.context().close()
    })
} else {
  test('a cold open paints within its budget (main-thread CPU, a phone, CPU ×4)', async ({ browser }) => {
    test.setTimeout(180_000)
    const [r] = await measureCold(browser, 4, 0, COLD_RUNS, true)
    printCold('', 4, 0, r!, true)
    const longest = median(r!.map((x) => x.longest[0]))
    const cpu = median(r!.map((x) => x.toPaint))
    console.log(
      `cold open guard: longest task ${longest} ms (budget ${COLD_TASK_BUDGET_MS}), CPU to paint ${cpu} ms (budget ${COLD_BUDGET_MS}), ${cpus().length} cores`,
    )
    expect(r!.filter((x) => !x.missing).length).toBe(r!.length)
    expect(longest).toBeLessThan(COLD_TASK_BUDGET_MS)
    expect(cpu).toBeLessThan(COLD_BUDGET_MS)
  })

  test('a session switch paints within its budget (main-thread CPU, 80 sessions)', async ({ browser }) => {
    test.setTimeout(180_000)
    const pages = await pagesFor(browser, 80, 1)
    const [m] = await measure(pages.slice(0, 1), sessionSwitch, CLICKS)
    print('', 80, 1, m!)
    expect(m!.runs.filter((r) => !r.missing).length).toBeGreaterThanOrEqual(5)
    expect(median(m!.runs.map((r) => r.toPaint))).toBeLessThan(BUDGET_MS)
  })

  test(`a ${LONG}-item conversation opens within the same budget (main-thread CPU)`, async ({ browser }) => {
    test.setTimeout(180_000)
    const pages = await pagesFor(browser, 0, 1, LONG)
    const [m] = await measure(pages.slice(0, 1), conversationOpen, CLICKS)
    print('', 0, 1, m!)
    expect(m!.runs.filter((r) => !r.missing).length).toBeGreaterThanOrEqual(5)
    expect(median(m!.runs.map((r) => r.toPaint))).toBeLessThan(BUDGET_MS)
  })
}
