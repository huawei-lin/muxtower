import 'fake-indexeddb/auto'
import { expect, it } from 'vitest'
import { latestByTag, noteTags, readTags, stillShown } from './shown-tags'

const SCOPE = 'https://app.example/push/hub-1/'

it("a tag's latest record says whether it may still be on screen, per registration", async () => {
  await noteTags(SCOPE, ['hub-1:a', 'hub-1:b'], true, 1)
  await noteTags(SCOPE, ['hub-1:b'], false, 2)
  await noteTags('https://app.example/push/hub-2/', ['hub-2:c'], true, 3)
  const latest = await readTags(SCOPE)
  expect(stillShown(latest).map((r) => r.tag)).toEqual(['hub-1:a'])
  expect(latest.get('hub-1:b')).toMatchObject({ shown: false, at: 2 })
  await noteTags(SCOPE, ['hub-1:b'], true, 4) // shown again
  expect(stillShown(await readTags(SCOPE)).map((r) => r.tag)).toEqual(['hub-1:a', 'hub-1:b'])
})

it('skips a record that is not one', () => {
  expect(latestByTag([{ scope: SCOPE } as never], SCOPE).size).toBe(0)
})
