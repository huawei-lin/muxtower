import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SettingGroup, SettingMore, moreSummary } from './setting-group'
import { SettingLink } from './setting-link'
import { SettingRow } from './setting-row'
import { SLIDE_PAGE, SlidePage, slideTransition } from './slide-page'

describe('SettingRow', () => {
  it('shows its label, help and control, enabled, with nothing to reset', () => {
    render(
      <SettingRow id="summaries.provider" label="Summaries" help="Who writes them.">
        <input aria-label="provider" />
      </SettingRow>,
    )
    expect(screen.getByText('Summaries')).toBeInTheDocument()
    expect(screen.getByText('Who writes them.')).toBeInTheDocument()
    expect(screen.getByLabelText('provider')).toBeEnabled()
    expect(screen.queryByRole('button', { name: /Back to the default/ })).toBeNull()
    expect(document.querySelector('[data-setting="summaries.provider"]')).not.toBeNull()
  })

  it('changed: offers Back to the default, which resets it', () => {
    const onReset = vi.fn()
    render(
      <SettingRow label="Model" changed={{ onReset }}>
        <input aria-label="model" />
      </SettingRow>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Back to the default: Model' }))
    expect(onReset).toHaveBeenCalledOnce()
  })

  it('locked: says which config key sets it, shows the value disabled, and offers no reset', () => {
    render(
      <SettingRow label="Model" locked={{ configKey: 'concierge.model' }} changed={{ onReset: () => {} }}>
        <input aria-label="model" defaultValue="opus" />
      </SettingRow>,
    )
    expect(screen.getByText('Set by the config file (concierge.model)')).toBeInTheDocument()
    expect(screen.getByLabelText('model')).toBeDisabled()
    expect(screen.getByLabelText('model')).toHaveValue('opus')
    expect(screen.queryByRole('button', { name: /Back to the default/ })).toBeNull()
  })

  it('scope: says where it applies', () => {
    const { rerender } = render(
      <SettingRow label="Theme" scope="device">
        <input aria-label="theme" />
      </SettingRow>,
    )
    expect(screen.getByText('this device')).toBeInTheDocument()
    rerender(
      <SettingRow label="Theme" scope="all">
        <input aria-label="theme" />
      </SettingRow>,
    )
    expect(screen.getByText('all devices')).toBeInTheDocument()
  })

  it('disabled: says why and disables the control', () => {
    render(
      <SettingRow label="Voice" disabled="Needs a microphone.">
        <input aria-label="voice" />
      </SettingRow>,
    )
    expect(screen.getByText('Needs a microphone.')).toBeInTheDocument()
    expect(screen.getByLabelText('voice')).toBeDisabled()
  })

  it('disabled: offers no reset either, as the control cannot be used', () => {
    render(
      <SettingRow label="Voice" disabled="Needs a microphone." changed={{ onReset: () => {} }}>
        <input aria-label="voice" />
      </SettingRow>,
    )
    expect(screen.queryByRole('button', { name: /Back to the default/ })).toBeNull()
  })

  it('describes its control by its help and why it cannot be used', () => {
    const { rerender } = render(
      <SettingRow label="Model" help="Which model it runs." locked={{ configKey: 'concierge.model' }}>
        <input aria-label="model" />
      </SettingRow>,
    )
    expect(screen.getByRole('group', { name: 'Model' })).toHaveAccessibleDescription(
      'Which model it runs. Set by the config file (concierge.model)',
    )
    rerender(
      <SettingRow label="Model" help="Which model it runs." disabled="Needs a login.">
        <input aria-label="model" />
      </SettingRow>,
    )
    expect(screen.getByRole('group', { name: 'Model' })).toHaveAccessibleDescription('Which model it runs. Needs a login.')
    rerender(
      <SettingRow label="Model">
        <input aria-label="model" />
      </SettingRow>,
    )
    expect(screen.getByRole('group', { name: 'Model' })).not.toHaveAttribute('aria-describedby')
  })
})

describe('SettingGroup', () => {
  it('titles one list: the picker first, its rows, then More', () => {
    render(
      <SettingGroup title="Concierge" picker={<p>picker</p>} more={<p>more</p>}>
        <p>row</p>
      </SettingGroup>,
    )
    const group = screen.getByRole('region', { name: 'Concierge' })
    const texts = within(group)
      .getAllByText(/^(picker|row|more)$/)
      .map((el) => el.textContent)
    expect(texts).toEqual(['picker', 'row', 'more'])
  })

  it('More: says what it holds and folds its rows open', () => {
    render(
      <SettingMore labels={['Style', 'Prompt', 'Limits']}>
        <p>limits row</p>
      </SettingMore>,
    )
    const toggle = screen.getByRole('button', { name: 'More: Style, Prompt, Limits' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('limits row')).toBeNull()
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(document.getElementById(toggle.getAttribute('aria-controls')!)).toContainElement(screen.getByText('limits row'))
  })

  it('More: opens at once where a search lands in it', () => {
    render(
      <SettingMore labels={['Limits']} defaultOpen>
        <p>limits row</p>
      </SettingMore>,
    )
    expect(screen.getByText('limits row')).toBeInTheDocument()
  })

  it('summarises its labels as written, the rest elided', () => {
    expect(moreSummary(['Style', 'MCP', 'Claude Code'])).toBe('More: Style, MCP, Claude Code')
    expect(moreSummary(['A1', 'Bb', 'Cc', 'Dd'])).toBe('More: A1, Bb, Cc, …')
  })
})

describe('SettingLink', () => {
  it('is the link it is given, with its label and value', () => {
    render(<SettingLink label="Claude Code" value="Sonnet, on" link={<a href="/settings/agents/claude-code" />} />)
    const link = screen.getByRole('link', { name: /Claude Code/ })
    expect(link).toHaveAttribute('href', '/settings/agents/claude-code')
    expect(link).toHaveTextContent('Sonnet, on')
  })
})

describe('SlidePage', () => {
  it('names its pane for the slide', () => {
    render(
      <SlidePage>
        <p>page</p>
      </SlidePage>,
    )
    expect(screen.getByText('page').parentElement).toHaveStyle({ viewTransitionName: SLIDE_PAGE })
  })

  it('pushes going deeper, pops going back, and swaps between siblings', () => {
    expect(slideTransition(0, 1)).toEqual({ types: ['slide-push'] })
    expect(slideTransition(2, 1)).toEqual({ types: ['slide-pop'] })
    expect(slideTransition(1, 1)).toBe(false)
  })
})
