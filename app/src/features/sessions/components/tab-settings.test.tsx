import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import { useSessionTabs } from '../tabs-store'
import { SessionTabsSettings } from './tab-settings'

describe('SessionTabsSettings', () => {
  beforeEach(() => {
    localStorage.clear()
    useSessionTabs.setState({ enabled: true, tabs: [] })
  })

  it('defaults to checked and toggles multi-tab mode for this browser', () => {
    render(<SessionTabsSettings />)
    const box = screen.getByRole('checkbox', { name: 'Open sessions in tabs' })
    expect(box).toBeChecked()

    fireEvent.click(box)
    expect(useSessionTabs.getState().enabled).toBe(false)
    expect(box).not.toBeChecked()

    fireEvent.click(box)
    expect(useSessionTabs.getState().enabled).toBe(true)
    expect(box).toBeChecked()
  })
})
