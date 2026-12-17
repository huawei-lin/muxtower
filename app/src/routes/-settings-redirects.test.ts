import { createMemoryHistory, createRouter } from '@tanstack/react-router'
import { beforeEach, expect, it } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { routeTree } from '@/routeTree.gen'

/** Where the router ends up from `path`: the old Daemons page and a daemon's settings page, for links in older
 *  notifications and bookmarks, each to its place under Settings. */
async function landing(path: string) {
  const router = createRouter({ routeTree, history: createMemoryHistory({ initialEntries: [path] }) })
  await router.load()
  const { pathname, hash, searchStr } = router.state.location
  return pathname + searchStr + (hash ? `#${hash}` : '')
}

beforeEach(() => useDaemonsStore.setState({ daemons: [] }))

it('the Daemons page and its anchors', async () => {
  expect(await landing('/daemons')).toBe('/settings/machines')
  expect(await landing('/daemons#plan-usage')).toBe('/settings/notifications?focus=notifications.plan_usage')
  expect(await landing('/daemons#diagnostics')).toBe('/settings/advanced#diagnostics')
  expect(await landing('/daemons#push-log')).toBe('/settings/advanced#push-log')
})

it("the plan accounts' old sub-page: its group, drawn on the category page", async () => {
  expect(await landing('/settings/notifications/plan-accounts')).toBe('/settings/notifications?focus=notifications.plan_usage')
  // Under another category's address: still its group's own category.
  expect(await landing('/settings/voice/plan-accounts')).toBe('/settings/notifications?focus=notifications.plan_usage')
})

it("a daemon's settings: its hub's page, a node's, a project's playbook", async () => {
  const hub = useDaemonsStore.getState().add({ name: 'build-box', url: 'https://hub.example', token: 't' })
  expect(await landing(`/daemons/${hub.id}/settings`)).toBe(`/settings/machines/${hub.id}/build-box`)
  expect(await landing(`/daemons/${hub.id}/settings?node=mini`)).toBe(`/settings/machines/${hub.id}/mini`)
  expect(await landing(`/daemons/${hub.id}/settings?playbook=acme%2Fweb`)).toBe(`/settings/teams/playbook?for=acme%2Fweb&hub=${hub.id}`)
  // A daemon this device does not know: Machines.
  expect(await landing('/daemons/gone/settings')).toBe('/settings/machines')
})
