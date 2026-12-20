import { afterEach, expect, it } from 'vitest'
import { scenes } from './scenes'
import { DEMO_DAEMON } from './scenes/session'
import { respond } from './server'
import { World } from './world'

const world = () => new World(scenes(), () => undefined)
const put = (body: string) => respond(world(), new Request(`${DEMO_DAEMON.url}/v1/runtimes/marks`, { method: 'PUT', body }))

afterEach(() => history.replaceState(null, '', '/'))

it('without ?logos the demo knows no logos, as an older hub', async () => {
  expect((await respond(world(), new Request(`${DEMO_DAEMON.url}/v1/runtimes/marks`))).status).toBe(409)
})

it('?logos=none: a malformed PUT body asks for nothing (no throw), a good one downloads its own shapes', async () => {
  history.replaceState(null, '', '/?logos=none')
  const bad = await put('{not json')
  expect(bad.status).toBe(200)
  expect(await bad.json()).toMatchObject({ enabled: true, logos: {} }) // unchanged
  const good = await (await put(JSON.stringify({ enabled: true }))).json()
  expect(Object.keys(good.logos)).toContain('codex')
  expect((window as unknown as { muxtowerMarksPuts: unknown[] }).muxtowerMarksPuts).toEqual([{}, { enabled: true }])
})
