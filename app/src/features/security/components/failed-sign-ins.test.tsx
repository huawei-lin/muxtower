import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { openIncident } from '@/fixtures/security'
import { wrapper } from '@/test/render'
import { fakeSecurity } from '../test/hub'
import { FailedSignIns } from './failed-sign-ins'

const DAY = 86_400_000

it('adds up the last 7 days’ incidents, and says nothing where there was none', async () => {
  const now = Date.now()
  const recent = fakeSecurity([openIncident(now), { ...openIncident(now - 30 * DAY), incident_id: 1 }], [])
  const shown = render(<FailedSignIns daemon={recent.daemon} />, { wrapper: wrapper() })
  expect(await screen.findByText('1,204 failed sign-ins in bursts in the last 7 days.')).toBeInTheDocument()
  shown.unmount()
  const quiet = fakeSecurity([openIncident(now - 30 * DAY)], [])
  const { container } = render(<FailedSignIns daemon={quiet.daemon} />, { wrapper: wrapper() })
  await new Promise((r) => setTimeout(r, 50))
  expect(container).toBeEmptyDOMElement()
})
