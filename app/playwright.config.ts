import { execFileSync } from 'node:child_process'
import { defineConfig, type ReporterDescription } from '@playwright/test'

// The terminal glyph suite (e2e/glyphs.spec.ts): fixtures drawn by the real TerminalView, checked for seams
// and drift in screenshots. Its page is served by Vite's dev server; the whole app's layout checks
// (e2e/layout.spec.ts) run on the demo (its made-up hub, `--mode demo`), served beside it.
// MUXTOWER_E2E_PORT: the first of two ports (the harness, then the demo). Not set: two free ones are picked
// (once: the choice is passed on to the test workers through the environment). The servers are always this
// run's own, started and stopped by Playwright: never one another worktree or project runs on a fixed port
// (whose code would be tested instead, and which a fixed port would collide with).
process.env.MUXTOWER_E2E_PORT ||= execFileSync('node', ['scripts/free-port-pair.mjs'], { encoding: 'utf8' }).trim()
const base = Number(process.env.MUXTOWER_E2E_PORT)
const reuse = false
process.env.MUXTOWER_E2E_DEMO = `http://127.0.0.1:${base + 1}/`
// CI (CI set, as GitHub sets it; land.sh does not) retries a failed test once, and records a trace of that retry;
// each run's JSON report (PLAYWRIGHT_JSON_OUTPUT_FILE, set by `npm run e2e:glyphs`) is read by
// `scripts/e2e-flaky.mjs`, which fails the job on more than one flaky test. Local runs never retry.
// The release-candidate workflow shards the app run (`--shard=i/n`): each shard writes a blob report instead
// (PLAYWRIGHT_BLOB_OUTPUT_DIR set), and `playwright merge-reports` joins them into the one JSON report (and an HTML
// one) that `e2e-flaky.mjs` reads.
const ci = !!process.env.CI
const reporter: ReporterDescription[] = !ci
  ? [['list']]
  : process.env.PLAYWRIGHT_BLOB_OUTPUT_DIR
    ? [['list'], ['blob']]
    : process.env.PLAYWRIGHT_JSON_OUTPUT_FILE
      ? [['list'], ['json']]
      : [['list']]
// A hang on CI ends the run, its report written (a test's own timeout does not cover a stuck worker or teardown):
// each of `e2e:glyphs`' two runs (app, then speed) has 18 minutes on CI, over twice the app run's 8 there (the speed
// run takes under one), under the CI step's 30. The report's top-level error then fails `scripts/e2e-flaky.mjs`, and
// the results upload. Where both runs share one step (`make glyphs`, ci.yml), a hang in the speed run after a slow app
// run is caught by the step's timeout alone, with no report: accepted, as that run is short. The release-candidate
// workflow gives each shard of the app run, and the speed run, a job and a step of its own.
const globalTimeout = ci ? 18 * 60_000 : 0

export default defineConfig({
  testDir: 'e2e',
  timeout: 30_000,
  globalTimeout,
  fullyParallel: true,
  retries: ci ? 1 : 0,
  reporter,
  // A click, a fill or a boundingBox waits at most this long for its element: one that is not there fails
  // in seconds, named, instead of waiting out the test's own timeout (a call that needs longer says so).
  use: { baseURL: `http://127.0.0.1:${base}`, actionTimeout: 10_000, trace: ci ? 'on-first-retry' : 'off' },
  // `speed` measures CPU time, which other work on the machine's cores raises: one test at a time, and
  // `npm run e2e:glyphs` runs it by itself, after the others. `long` (e2e/long-session.spec.ts: a scripted
  // session counting what grows) is opt-in: it exists only while MUXTOWER_LONG_SESSION is set (`npm run e2e:long`),
  // so no CI run has it.
  projects: [
    { name: 'app', testIgnore: /switch-speed|long-session/ },
    // Its own output folder: its run (after the app's) cleans only that, so the app run's traces stay.
    { name: 'speed', testMatch: /switch-speed/, workers: 1, outputDir: 'test-results/speed', use: { trace: 'off' } },
    { name: 'webkit', testIgnore: /switch-speed|long-session/, outputDir: 'test-results/webkit', use: { browserName: 'webkit' } },
    ...(process.env.MUXTOWER_LONG_SESSION ? [{ name: 'long', testMatch: /long-session/, outputDir: 'test-results/long' }] : []),
  ],
  webServer: [
    {
      command: `npx vite --port ${base} --strictPort --host 127.0.0.1`,
      url: `http://127.0.0.1:${base}/e2e/glyphs.html`,
      reuseExistingServer: reuse,
      timeout: 60_000,
    },
    {
      command: `npx vite --mode demo --port ${base + 1} --strictPort --host 127.0.0.1`,
      url: `http://127.0.0.1:${base + 1}/`,
      reuseExistingServer: reuse,
      timeout: 60_000,
    },
  ],
})
