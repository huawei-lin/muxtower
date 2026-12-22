import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { wrapper } from '@/test/render'
import { useApproveHandoff } from '../model/approve-handoff'
import { AddDaemonDialog } from './add-daemon-dialog'

const navigate = vi.fn()
vi.mock('@tanstack/react-router', async (actual) => ({
  ...(await actual<typeof import('@tanstack/react-router')>()),
  useNavigate: () => navigate,
}))

it("Add a daemon's scanner takes a pairing request's QR to the approve page, its secret handed over in memory", () => {
  const close = vi.fn()
  render(<AddDaemonDialog open onOpenChange={close} />, { wrapper: wrapper() })
  fireEvent.click(screen.getByRole('tab', { name: 'Link' }))
  fireEvent.change(screen.getByLabelText('Pairing link'), {
    target: { value: 'https://build-box.example/pair/approve#r=req-1&s=approve-secret-xxxxxxxxxxxxxxxx&u=https%3A%2F%2Fbuild-box.example' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(close).toHaveBeenCalledWith(false)
  expect(navigate).toHaveBeenCalledWith({ to: '/pair/approve' })
  expect(useApproveHandoff.getState().take()).toEqual({
    id: 'req-1',
    secret: 'approve-secret-xxxxxxxxxxxxxxxx',
    askedAt: 'https://build-box.example',
  })
  expect(useApproveHandoff.getState().take()).toBeNull()
})
