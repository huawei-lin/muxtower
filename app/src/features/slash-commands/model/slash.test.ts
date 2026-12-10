import { describe, expect, it } from 'vitest'
import type { SlashCommand } from '@/lib/api/types'
import { MAX_SHOWN, slashAt, suggestedCommands } from './slash'

const at = (hour: number) => new Date(Date.UTC(2026, 2, 1, hour)).toISOString()
const cmd = (command: string, uses: number, hour: number, text = `/${command}`): SlashCommand => ({
  runtime: 'claude-code', command, text, uses, last_used: at(hour),
}) // prettier-ignore

describe('slashAt', () => {
  it('is the slash and one word filling the box, the caret in it', () => {
    expect(slashAt('/', 1)).toEqual({ start: 0, query: '' })
    expect(slashAt('/com', 4)).toEqual({ start: 0, query: 'com' })
    expect(slashAt('/com', 0)).toBeNull() // the caret before the slash
    expect(slashAt('', 0)).toBeNull()
    expect(slashAt('/model opus', 3)).toBeNull() // an argument: a message now
    expect(slashAt('hi /com', 7)).toBeNull() // not at the start
    expect(slashAt('/usr/bin', 8)).toBeNull() // a path
  })
})

describe('suggestedCommands', () => {
  const list = [
    cmd('clear', 3, 9), cmd('compact', 5, 1), cmd('model', 3, 10, '/model opus'), cmd('cost', 1, 12), cmd('review', 2, 2),
  ] // prettier-ignore

  it('offers those used at least twice, the most used first, ties by the latest', () => {
    expect(suggestedCommands(list, '').map((c) => c.text)).toEqual(['/compact', '/model opus', '/clear', '/review'])
  })

  it('filters by the start of the word, in any case', () => {
    expect(suggestedCommands(list, 'c').map((c) => c.command)).toEqual(['compact', 'clear']) // not /cost: once
    expect(suggestedCommands(list, 'CL').map((c) => c.command)).toEqual(['clear'])
    expect(suggestedCommands(list, 'x')).toEqual([])
  })

  it('offers nothing under two uses, and at most six', () => {
    expect(suggestedCommands([cmd('cost', 1, 1)], '')).toEqual([])
    const many = Array.from({ length: 9 }, (_, i) => cmd(`c${i}`, 2 + i, i))
    expect(suggestedCommands(many, '').map((c) => c.command)).toEqual(['c8', 'c7', 'c6', 'c5', 'c4', 'c3'])
    expect(MAX_SHOWN).toBe(6)
  })
})
