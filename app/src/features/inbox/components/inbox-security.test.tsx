import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { expect, it } from 'vitest'
import { openIncident, summaryOf } from '@/fixtures/security'
import { renderInRouter } from '@/features/security/test/hub'
import { fakeHub, item } from '../test/hub'
import type { InboxDirectory } from '../model/item'
import { InboxView } from './inbox-view'

const directory: InboxDirectory = { projects: [], sessionName: () => undefined }

it("puts a security incident's item first, as a row of its own, outside the order; done as any item", async () => {
  const security = summaryOf(openIncident(Date.now()))
  const hub = fakeHub([
    item(1, 'Plan the launch'),
    item(2, 'Failed sign-ins on build-box: 132 attempts in the last hour', { security, version: 5 }),
    item(3, 'Tidy the docs'),
  ])
  renderInRouter(<InboxView directory={directory} />)
  const row = await screen.findByRole('listitem', { name: /^Security incident: 132 failed sign-ins/ })
  const rows = [...document.querySelectorAll('li[data-item]')].map((li) => li.getAttribute('data-item'))
  expect(rows).toEqual(['2', '1', '3'])
  // Its own words, not the item's text; no done box, no handle: never sorted.
  expect(within(row).queryByText(/^Failed sign-ins on build-box/)).toBeNull()
  expect(within(row).queryByRole('checkbox')).toBeNull()
  expect(within(row).queryByRole('button', { name: /^Move/ })).toBeNull()
  fireEvent.keyDown(within(row).getByRole('button', { name: 'More for this incident' }), { key: 'Enter' })
  fireEvent.click(within(await screen.findByRole('menu')).getByRole('menuitem', { name: 'Done' }))
  await waitFor(() => expect(hub.patches()).toEqual([{ method: 'PATCH', path: '/v1/inbox/2', body: { status: 'done', if_version: 5 } }]))
})
