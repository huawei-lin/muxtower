import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { ItemView } from './conversation-items'

describe('SwitchDivider', () => {
  it('renders synced cross-agent divider and expands handoff summary on click', () => {
    const item: ConversationItem = {
      seq: 1_000_000_000,
      kind: 'switch',
      text: 'Handed off 4 message(s) from Codex to Antigravity CLI (full verbatim)',
      switch: {
        from_runtime: 'codex',
        from_label: 'Codex',
        to_runtime: 'antigravity',
        to_label: 'Antigravity CLI',
        mode: 'full',
        status: 'synced',
        summary: 'Handed off 4 message(s) from Codex to Antigravity CLI (full verbatim)',
      },
    }
    render(<ItemView item={item} />)
    expect(screen.getByText('Codex → Antigravity CLI')).toBeInTheDocument()
    expect(screen.getByText('Context synced')).toBeInTheDocument()
    expect(screen.queryByText(/Handed off 4 message/)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button'))
    expect(screen.getByText(/Handed off 4 message/)).toBeInTheDocument()
  })

  it('renders delta resume and failure states clearly', () => {
    const failed: ConversationItem = {
      seq: 2_000_000_000,
      kind: 'switch',
      switch: {
        from_runtime: 'antigravity',
        from_label: 'Antigravity CLI',
        to_runtime: 'codex',
        to_label: 'Codex',
        mode: 'delta',
        status: 'failed',
        error: 'Codex did not reach an idle prompt in time',
      },
    }
    render(<ItemView item={failed} />)
    expect(screen.getByText('Context sync failed')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button'))
    expect(screen.getByText('Codex did not reach an idle prompt in time')).toBeInTheDocument()
  })
})
