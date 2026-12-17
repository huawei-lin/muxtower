import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { expect, it } from 'vitest'
import { DemoSettings } from '@/demo/settings'
import { APP_LAYOUT } from './app-layout'
import { DEVICE_SPECS } from './device-rows'

// The split (`docs/design.md` › Settings from the app): the hub's settings and this device's are apart. A device row is never a catalog key,
// sits in a group the page has, and nothing under features/settings names a catalog key but the panels' own hooks.
const catalog = new DemoSettings().list('demo').settings.map((s) => s.key)

it("no device row is one of the hub's settings, and each is in a group of the page", () => {
  expect(DEVICE_SPECS.filter((d) => catalog.includes(d.key)).map((d) => d.key)).toEqual([])
  const groups = new Set(APP_LAYOUT.groups.map((g) => g.id))
  expect(DEVICE_SPECS.filter((d) => !groups.has(d.group)).map((d) => d.key)).toEqual([])
})

const files = (dir: string): string[] =>
  readdirSync(dir).flatMap((f) => {
    const path = join(dir, f)
    return statSync(path).isDirectory() ? files(path) : /\.tsx?$/.test(f) && !/\.test\./.test(f) ? [path] : []
  })

it("names no catalog key in features/settings but in a panel's own hook", () => {
  const root = join(__dirname, '..')
  const named = files(root)
    .filter((f) => !f.includes(`${join(root, 'panels')}`))
    .flatMap((f) => catalog.filter((key) => readFileSync(f, 'utf8').includes(`'${key}'`)).map((key) => `${f.slice(root.length)}: ${key}`))
  expect(named).toEqual([])
})
