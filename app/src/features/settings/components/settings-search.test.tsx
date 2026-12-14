import { fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import { APP_LAYOUT } from '../model/app-layout'
import { pageModel } from '../model/page-model'
import { SETTINGS_SLIDE } from '../model/slide'
import { SettingsSearch } from './settings-search'

const navigate = vi.hoisted(() => vi.fn())
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigate,
  Link: ({ children, params, search }: { children?: ReactNode; params?: object; search?: object }) => (
    <a href={JSON.stringify({ params, search })}>{children}</a>
  ),
}))

const categories = pageModel(
  { machine: 'hub', layout: APP_LAYOUT, settings: [] },
  [{ key: 'device.live_mic', group: 'voice.live', label: 'Microphone', help: 'What Live listens with.' }],
  new Set(['dictionary']),
)

it('shows the categories until there is a query, then what it finds and where; Enter goes to the first, Escape clears', () => {
  render(
    <SettingsSearch categories={categories}>
      <p>the categories</p>
    </SettingsSearch>,
  )
  const box = screen.getByRole('searchbox', { name: 'Search settings' })
  expect(screen.getByText('the categories')).toBeInTheDocument()
  fireEvent.change(box, { target: { value: 'microphone' } })
  expect(screen.queryByText('the categories')).toBeNull()
  const found = screen.getByRole('list', { name: 'Settings found' })
  expect(found).toHaveTextContent('MicrophoneVoice › Live mode')
  expect(screen.getByText('1 setting found')).toHaveAttribute('aria-live', 'polite')
  fireEvent.keyDown(box, { key: 'Enter' })
  expect(navigate).toHaveBeenCalledWith({
    to: '/settings/$category',
    params: { category: 'voice' },
    search: { focus: 'device.live_mic' },
    viewTransition: SETTINGS_SLIDE,
  })
  expect(box).toHaveValue('')
  fireEvent.change(box, { target: { value: 'zzz' } })
  expect(screen.getByText('No setting matches “zzz”.')).toBeInTheDocument()
  expect(screen.getByText('No setting matches')).toHaveAttribute('aria-live', 'polite')
  fireEvent.keyDown(box, { key: 'Escape' })
  expect(screen.getByText('the categories')).toBeInTheDocument()
})
