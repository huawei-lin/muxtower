import { render, screen, within } from '@testing-library/react'
import { expect, it } from 'vitest'
import { PathHop, PathHops } from './path-hop'

it('lists the places of a path in order, an arrow before each but the first', () => {
  render(
    <PathHops label="Path to acme-vps">
      <PathHop icon={null} title="This device" />
      <PathHop icon={null} title="Cloudflare" sub="Reported by the proxy" tone="danger" />
      <PathHop icon={null} title="acme-vps" />
    </PathHops>,
  )
  const hops = within(screen.getByRole('list', { name: 'Path to acme-vps' })).getAllByRole('listitem')
  expect(hops.map((h) => h.textContent)).toEqual(['This device', 'CloudflareReported by the proxy', 'acme-vps'])
  expect(hops.map((h) => h.querySelectorAll('svg').length)).toEqual([0, 1, 1])
})
