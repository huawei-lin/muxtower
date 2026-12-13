import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { StartingFresh } from './starting-fresh'

const session = wholeSession({ id: 's1', name: 'api', cwd: '/home/dev/api' })

describe('StartingFresh', () => {
  it('stands in for the message box while it starts fresh, saying which step it is on', () => {
    const { rerender } = render(<StartingFresh session={{ ...session, fresh_start: 'clearing' }} />)
    expect(screen.getByRole('status')).toHaveTextContent('Starting fresh… clearing its conversation.')
    rerender(<StartingFresh session={{ ...session, fresh_start: 'handing_over' }} />)
    expect(screen.getByRole('status')).toHaveTextContent('Starting fresh… telling it its role.')
    rerender(<StartingFresh session={session} />)
    expect(screen.queryByRole('status')).toBeNull()
  })
})
