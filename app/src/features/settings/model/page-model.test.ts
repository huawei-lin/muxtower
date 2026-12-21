import { expect, it } from 'vitest'
import { DemoSettings } from '@/demo/settings'
import type { MachineSettings, SettingView } from '@/lib/api/types'
import { APP_LAYOUT } from './app-layout'
import { DEVICE_GROUP, OTHER_GROUP, findRow, pageModel, pendingOf, rowKey, type DeviceRowSpec } from './page-model'

const view = (key: string, over: Partial<SettingView> = {}) =>
  ({ key, label: key, help: '', section: 'Sec', group: 'sessions.list', kind: 'bool', applies: 'now', value: true, default: true,
    source: 'default', pending: false, choices: [], hub_only: false, more: false, hidden: false, switch_off: null, switch_on: null, ...over,
  }) as SettingView // prettier-ignore
const device: DeviceRowSpec[] = [{ key: 'device.a', group: 'sessions.list', label: 'Here' }]
const keys = (data: MachineSettings | undefined, panels = new Set<string>()) =>
  pageModel(data, device, panels).map((c) => [c.id, c.groups.map((g) => [g.id, g.rows.map(rowKey), g.more.map(rowKey), g.panels])])

it("places the hub's rows by its layout, then this device's; More apart; hidden, unknown and empty as they should be", () => {
  const data: MachineSettings = {
    machine: 'hub',
    layout: APP_LAYOUT,
    settings: [view('a.b'), view('a.more', { more: true }), view('a.gone', { hidden: true }), view('a.new', { group: 'no.such' })],
  }
  const model = pageModel(data, device, new Set(['dictionary']))
  const list = model.find((c) => c.id === 'sessions')!.groups.find((g) => g.id === 'sessions.list')!
  expect(list.rows.map(rowKey)).toEqual(['a.b', 'device.a'])
  expect(list.more.map(rowKey)).toEqual(['a.more'])
  expect(findRow(model, 'a.new')).toEqual({ category: 'advanced', group: OTHER_GROUP, more: false })
  expect(findRow(model, 'a.gone')).toBeNull()
  // A panel the app knows is kept, one it does not dropped; a group with nothing in it is not on the page.
  expect(model.find((c) => c.id === 'voice')!.groups.map((g) => [g.id, g.panels])).toEqual([['voice.dictation', ['dictionary']]])
  expect(model.every((c) => c.groups.length > 0)).toBe(true)
})

it('an older hub without a layout: its rows by section in a category of their own, first, the device rows as ever', () => {
  const model = keys({ machine: 'hub', settings: [view('a.b', { group: '', section: 'Sessions' })] })
  expect(model[0]).toEqual(['machine', [['machine.Sessions', ['a.b'], [], []]]])
  expect(model).toContainEqual(['sessions', [['sessions.list', ['device.a'], [], []]]])
  // None paired: this device's rows on their own.
  expect(keys(undefined)).toEqual([['sessions', [['sessions.list', ['device.a'], [], []]]]])
})

it("a device row whose group the hub does not have goes to This device's own group", () => {
  const model = pageModel({ machine: 'hub', layout: { categories: APP_LAYOUT.categories, groups: [] }, settings: [] }, device, new Set())
  expect(findRow(model, 'device.a')).toEqual({ category: 'device', group: DEVICE_GROUP, more: false })
})

it('one restart line: how many changes wait, the first, and on which of the machines shown', () => {
  const hub = { machine: 'hub', settings: [view('a'), view('b', { pending: true, label: 'Bee' })] }
  const laptop = { machine: 'laptop', settings: [view('c', { pending: true }), view('d', { pending: true })] }
  expect(pendingOf([hub])).toEqual({ count: 1, first: 'Bee', machines: ['hub'] })
  expect(pendingOf([hub, laptop])).toEqual({ count: 3, first: 'Bee', machines: ['hub', 'laptop'] })
  expect(pendingOf([{ machine: 'hub', settings: [view('a')] }, undefined])).toBeNull()
})

it("the demo's hub has a group for each of its rows", () => {
  const data = new DemoSettings().list('demo')
  const groups = new Set(data.layout!.groups.map((g) => g.id))
  expect(data.settings.filter((s) => !groups.has(s.group)).map((s) => s.key)).toEqual([])
})

it('names the existing teams.inbox settings group Todo in the demo and fallback layout', () => {
  expect(APP_LAYOUT.groups.find((group) => group.id === 'teams.inbox')?.title).toBe('Todo')
})
