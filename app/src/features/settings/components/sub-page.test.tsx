import { render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { SubPage } from './sub-page'

vi.mock('../api/use-settings', () => ({
  useMachineSettings: () => ({ data: undefined }),
  useChangeSettings: () => ({ mutate: vi.fn(), isPending: false, error: null }),
}))
vi.mock('@/features/playbook/components/playbook-settings', () => ({
  PlaybookSettings: ({ daemonId, project }: { daemonId: string; project?: string }) => (
    <p>
      playbook of {daemonId} for {project}
    </p>
  ),
}))

beforeEach(() =>
  useDaemonsStore.setState({
    daemons: [
      { id: 'h1', name: 'nas', url: 'https://nas.example', token: 't' } as Daemon,
      { id: 'h2', name: 'box2', url: 'https://box2.example', token: 't' } as Daemon,
    ],
  }),
)

const page = (hub?: string) => render(<SubPage page="playbook" project="acme/web" hub={hub} />, { wrapper: wrapper() })

it('of the first hub by default, of the one named where there are two', () => {
  page()
  expect(screen.getByText('playbook of h1 for acme/web')).toBeInTheDocument()
})

it('of the hub named', () => {
  page('h2')
  expect(screen.getByText('playbook of h2 for acme/web')).toBeInTheDocument()
})

it('a hub this device does not know: said', () => {
  page('gone')
  expect(screen.getByText(/Unknown daemon/)).toBeInTheDocument()
})
