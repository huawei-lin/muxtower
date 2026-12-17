// The e2e runs' flaky tests (failed, then passed on CI's one retry), read from Playwright's JSON reports:
// each one named in the log, and more than one fails (exit 1). One flaky test is tolerated, never ignored: it is
// still a bug to fix. A report missing (its run failed before writing it, or never ran) is said and skipped: that
// run's own failure fails the job. With GITHUB_OUTPUT set, writes `flaky=<count>` there. Each one is also a
// `::warning` annotation on its spec's line, so a tolerated one shows on the run's summary. A report with an error of
// the whole run (its globalTimeout hit, a teardown that hung: the tests that did not run count as skipped) fails too.
// Usage: node scripts/e2e-flaky.mjs <report.json>...
import fs from 'node:fs'
import path from 'node:path'

const repo = path.resolve(import.meta.dirname, '../..') // annotations name files from the repository's root

const MAX = 1
const flaky = []
const runErrors = []
for (const file of process.argv.slice(2)) {
  if (!fs.existsSync(file)) {
    console.log(`e2e-flaky: no report at ${file}`)
    continue
  }
  const report = JSON.parse(fs.readFileSync(file, 'utf8'))
  for (const error of report.errors ?? []) runErrors.push(`${file}: ${error.message ?? 'error'}`)
  const root = path.relative(repo, report.config?.rootDir ?? '') // the spec files' folder (testDir)
  const walk = (suite, titles) => {
    for (const spec of suite.specs ?? [])
      for (const test of spec.tests ?? [])
        if (test.status === 'flaky') {
          const title = [...titles, spec.title].join(' › ')
          flaky.push({
            name: `[${test.projectName}] ${spec.file}:${spec.line} › ${title}`,
            file: path.posix.join(root, spec.file),
            line: spec.line,
            title,
          })
        }
    for (const child of suite.suites ?? []) walk(child, child.title && child.title !== child.file ? [...titles, child.title] : titles)
  }
  for (const suite of report.suites ?? []) walk(suite, [])
}
for (const { name, file, line, title } of flaky) {
  console.log(`flaky: ${name}`)
  console.log(`::warning file=${file},line=${line}::flaky: ${title.replace(/%/g, '%25').replace(/\r/g, '%0D').replace(/\n/g, '%0A')}`)
}
console.log(`e2e-flaky: ${flaky.length} flaky (at most ${MAX} tolerated)`)
if (process.env.GITHUB_OUTPUT) fs.appendFileSync(process.env.GITHUB_OUTPUT, `flaky=${flaky.length}\n`)
for (const error of runErrors) console.log(`::error::e2e run failed: ${error.split('\n')[0].replace(/%/g, '%25').replace(/\r/g, '%0D')}`)
process.exit(flaky.length > MAX || runErrors.length ? 1 : 0)
