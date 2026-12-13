// The e2e runs' flaky tests (failed, then passed on CI's one retry), read from Playwright's JSON reports:
// each one named in the log, and more than one fails (exit 1). One flaky test is tolerated, never ignored: it is
// still a bug to fix. A report missing (its run failed before writing it, or never ran) is said and skipped: that
// run's own failure fails the job. With GITHUB_OUTPUT set, writes `flaky=<count>` there.
// Usage: node scripts/e2e-flaky.mjs <report.json>...
import fs from 'node:fs'

const MAX = 1
const flaky = []
for (const file of process.argv.slice(2)) {
  if (!fs.existsSync(file)) {
    console.log(`e2e-flaky: no report at ${file}`)
    continue
  }
  const walk = (suite, path) => {
    for (const spec of suite.specs ?? [])
      for (const test of spec.tests ?? [])
        if (test.status === 'flaky') flaky.push(`[${test.projectName}] ${spec.file}:${spec.line} › ${[...path, spec.title].join(' › ')}`)
    for (const child of suite.suites ?? []) walk(child, child.title && child.title !== child.file ? [...path, child.title] : path)
  }
  for (const suite of JSON.parse(fs.readFileSync(file, 'utf8')).suites ?? []) walk(suite, [])
}
for (const name of flaky) console.log(`flaky: ${name}`)
console.log(`e2e-flaky: ${flaky.length} flaky (at most ${MAX} tolerated)`)
if (process.env.GITHUB_OUTPUT) fs.appendFileSync(process.env.GITHUB_OUTPUT, `flaky=${flaky.length}\n`)
process.exit(flaky.length > MAX ? 1 : 0)
