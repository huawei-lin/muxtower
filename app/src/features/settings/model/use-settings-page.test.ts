import { expect, it } from 'vitest'
import type { SettingView } from '@/lib/api/types'
import { onMachine } from './use-settings-page'

const view = (key: string, value: unknown, hub_only = false) => ({ key, value, hub_only }) as SettingView

it("a node picked: its own per-machine settings in place of the hub's; the hub-only ones stay the hub's", () => {
  const hub = { machine: 'hub', settings: [view('recovery.mode', 'ask'), view('notify.agent_started', 'needs', true)] }
  const node = { machine: 'mac', settings: [view('recovery.mode', 'off'), view('notify.agent_started', 'off', true), view('old.key', 1)] }
  expect(onMachine(hub, node).settings.map((s) => [s.key, s.value])).toEqual([
    ['notify.agent_started', 'needs'],
    ['recovery.mode', 'off'],
    ['old.key', 1],
  ])
  expect(onMachine(hub, node).machine).toBe('hub')
})
