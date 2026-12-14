import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import type { SettingView } from '@/lib/api/types'
import { wrapper } from '@/test/render'
import { ServerRow } from './group-view'

const view = (over: Partial<SettingView>) =>
  ({ key: 'a.provider', label: 'Summarize replies with', help: '', section: 'S', kind: 'choice', applies: 'now', value: 'off',
    default: 'off', source: 'default', pending: false, choices: ['off'], switch_off: 'off', switch_on: null,
    switch_none: 'No agent here can summarize', ...over }) as SettingView // prettier-ignore

it('a switch nothing here can turn on: off, disabled, saying why; one that can: enabled', () => {
  const change = { set: () => undefined, busy: false }
  const { rerender } = render(<ServerRow view={view({})} change={change} />, { wrapper: wrapper() })
  expect(screen.getByRole('switch', { name: 'Summarize replies with' })).toBeDisabled()
  expect(screen.getByText('No agent here can summarize')).toBeInTheDocument()
  rerender(<ServerRow view={view({ choices: ['off', 'codex'], switch_on: 'codex' })} change={change} />)
  expect(screen.getByRole('switch', { name: 'Summarize replies with' })).toBeEnabled()
  expect(screen.queryByText('No agent here can summarize')).toBeNull()
})
