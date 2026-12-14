import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, it } from 'vitest'
import { RUNTIME_ICONS } from './runtime-icons'

it("are the shipped runtimes' marks, byte for byte", () => {
  const defaults = join(process.cwd(), '../daemon/src/muxtower/runtimes/defaults') // vitest runs in app/
  for (const [runtime, icon] of Object.entries(RUNTIME_ICONS)) {
    const toml = readFileSync(join(defaults, `${runtime}.toml`), 'utf8')
    expect(toml).toContain(`icon = "${icon.file}"`)
    expect(icon.svg).toBe(readFileSync(join(defaults, icon.file), 'utf8'))
  }
})
