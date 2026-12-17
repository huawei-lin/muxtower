import { describe, expect, it } from 'vitest'
import { dialogReason, runtimeLabel } from './agent-state'

describe('an agent’s name as people read it', () => {
  it('is the daemon’s runtime_label, else (an older daemon) its runtime, else "agent"', () => {
    expect(runtimeLabel({ runtime: 'claude-code', runtime_label: 'Claude Code' })).toBe('Claude Code')
    expect(runtimeLabel({ runtime: 'opencode' })).toBe('opencode')
    expect(runtimeLabel({ runtime: 'opencode', runtime_label: null })).toBe('opencode')
    expect(runtimeLabel({})).toBe('agent')
  })

  it('names whose dialog a session waits on, with the right article', () => {
    expect(dialogReason('Claude Code')).toBe('Waiting on a Claude Code dialog')
    expect(dialogReason('OpenCode')).toBe('Waiting on an OpenCode dialog')
    expect(dialogReason('agent')).toBe('Waiting on an agent dialog')
    expect(dialogReason(undefined)).toBe('Waiting on a dialog')
  })
})
