import { expect, it } from 'vitest'
import type { SettingView } from '@/lib/api/types'
import { destination } from '../components/settings-search'
import { pageModel, type DeviceRowSpec } from './page-model'
import { APP_LAYOUT } from './app-layout'
import { search, searchIndex, type SearchablePanel } from './search'

const view = (key: string, over: Partial<SettingView>) =>
  ({ key, label: key, help: '', section: 'S', group: 'sessions.restart', kind: 'bool', applies: 'now', value: true, default: true,
    source: 'default', pending: false, choices: [], hub_only: false, more: false, hidden: false, switch_off: null, switch_on: null, ...over,
  }) as SettingView // prettier-ignore

const PANELS: Record<string, SearchablePanel> = {
  dictionary: { id: 'dictionary', title: 'Dictionary', words: 'words names spelling recognition', page: true },
  'search-status': { id: 'search-status', title: 'Search index', words: 'index status' },
}
const device: DeviceRowSpec[] = [
  { key: 'device.chips', group: 'sessions.list', label: 'Switch chips with a wheel', help: 'Shift and the wheel' },
]
const categories = pageModel(
  {
    machine: 'hub',
    layout: APP_LAYOUT,
    settings: [
      view('recovery.mode', { label: 'Interrupted sessions', help: 'started again after a restart' }),
      view('archive.days', { label: 'List archived sessions for', group: 'sessions.archive', help: 'days', more: true }),
      view('restart.note', { label: 'Restart note', group: 'sessions.archive', help: 'what a session is told' }),
    ],
  },
  device,
  new Set(Object.keys(PANELS)),
)
const index = searchIndex(categories, (id) => PANELS[id])
const labels = (q: string) => search(index, q).map((e) => e.label)

it('finds by label first, then help, then the group and words; every word must be there', () => {
  expect(labels('restart')).toEqual(['Restart note', 'Interrupted sessions'])
  expect(labels('archived')).toEqual(['List archived sessions for'])
  expect(labels('wheel shift')).toEqual(['Switch chips with a wheel'])
  expect(labels('wheel nothing')).toEqual([])
  expect(labels('  ')).toEqual([])
})

it("finds a row under More, and a sub-page's panel by its words; each says where it is", () => {
  const [archived] = search(index, 'archived')
  expect(archived.where).toBe('Sessions › Archive')
  expect(destination(archived)).toEqual({ to: '/settings/$category', params: { category: 'sessions' }, search: { focus: 'archive.days' } })
  const [dictionary] = search(index, 'spelling')
  expect(dictionary.label).toBe('Dictionary')
  expect(destination(dictionary)).toEqual({ to: '/settings/$category/$page', params: { category: 'voice', page: 'dictionary' } })
  // A panel drawn in its group: the group is landed on.
  const [status] = search(index, 'index status')
  expect(destination(status)).toEqual({ to: '/settings/$category', params: { category: 'sessions' }, search: { focus: 'sessions.search' } })
})
