import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { MachineLabel } from './machine-label'

const m = vi.hoisted(() => ({ mutate: vi.fn() }))
vi.mock('../api/use-nodes', () => ({ useLabelMachine: () => ({ mutate: m.mutate, isPending: false, error: null }) }))

beforeEach(() => m.mutate.mockReset())

it('renames a machine in place, pre-filled; emptied, its name is shown again', async () => {
  render(<MachineLabel daemonId="h1" name="build-box" label="Lab" />)
  expect(screen.getByText('(build-box)')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Rename Lab' }))
  const input = screen.getByRole('textbox', { name: 'Name build-box is shown as' })
  expect(input).toHaveValue('Lab')
  fireEvent.change(input, { target: { value: ' Workshop ' } })
  fireEvent.submit(input)
  expect(m.mutate).toHaveBeenCalledWith({ name: 'build-box', label: 'Workshop' }, expect.anything())
  fireEvent.change(input, { target: { value: '  ' } })
  fireEvent.submit(input)
  await waitFor(() => expect(m.mutate).toHaveBeenLastCalledWith({ name: 'build-box', label: null }, expect.anything()))
})
