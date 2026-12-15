import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import { useSessionTabs } from '../tabs-store'
import { PinTabButton } from './pin-tab-button'

describe('PinTabButton', () => {
  beforeEach(() => {
    localStorage.clear()
    useSessionTabs.setState({ enabled: true, tabs: [], activeKey: null })
  })

  it('pins and unpins the current session tab in one click even when it is the only tab', () => {
    render(<PinTabButton daemonId="d1" sessionId="s1" name="Alpha" />)
    const btn = screen.getByRole('button', { name: 'Pin tab' })
    expect(btn).toHaveAttribute('aria-pressed', 'false')

    fireEvent.click(btn)
    expect(useSessionTabs.getState().tabs).toEqual([{ key: 'd1/s1', daemonId: 'd1', sessionId: 's1', name: 'Alpha', pinned: true }])
    const unpinBtn = screen.getByRole('button', { name: 'Unpin tab' })
    expect(unpinBtn).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(unpinBtn)
    expect(useSessionTabs.getState().tabs).toEqual([{ key: 'd1/s1', daemonId: 'd1', sessionId: 's1', name: 'Alpha' }])
    expect(screen.getByRole('button', { name: 'Pin tab' })).toHaveAttribute('aria-pressed', 'false')
  })
})
