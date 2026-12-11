import { expect, it } from 'vitest'
import { sentSlash, slashRoute } from './slash-commands'

const offered = async (world: object, runtime: string) => {
  const url = new URL(`http://demo.invalid/v1/slash-commands?runtime=${runtime}`)
  const answer = slashRoute(world, 'GET', url.pathname, url)!
  return ((await answer.json()) as { commands: { text: string; uses: number }[] }).commands.map((c) => `${c.text} ${c.uses}`)
}

it('offers an argument only once the same full text is sent twice, as the daemon does', async () => {
  const world = {}
  sentSlash(world, 'claude-code', '/compact keep the billing notes') // a one-off: /compact stays bare
  expect(await offered(world, 'claude-code')).toContain('/compact 10')
  sentSlash(world, 'claude-code', '/tmp is full, my password is example') // new: offered bare once used twice
  sentSlash(world, 'claude-code', '/tmp')
  expect(await offered(world, 'claude-code')).toContain('/tmp 2')
  sentSlash(world, 'claude-code', '/model sonnet')
  expect(await offered(world, 'claude-code')).toContain('/model opus 6')
  sentSlash(world, 'claude-code', '/model sonnet')
  expect(await offered(world, 'claude-code')).toContain('/model sonnet 7')
})
