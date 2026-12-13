import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { BarLegend, StackedBars, type BarSeries } from './stacked-bars'

const series: BarSeries[] = [
  { name: 'Cache read', tone: 'faint', total: '41.2M' },
  { name: 'Output', tone: 'strong', total: '0.6M' },
]

it('stacks each bar, scaled to the tallest, the first series at the bottom', () => {
  render(
    <StackedBars
      label="Tokens per day"
      series={series}
      bars={[
        { label: 'Mon', values: [60, 20] },
        { label: 'Today', values: [30, 10] },
      ]}
    />,
  )
  const chart = screen.getByRole('img', { name: 'Tokens per day' })
  const [read, out] = chart.querySelectorAll('[data-bar="Mon"] rect')
  expect(read).toHaveAttribute('height', '93')
  expect(read).toHaveClass('fill-chart-faint')
  expect(Number(out!.getAttribute('y')) + Number(out!.getAttribute('height'))).toBe(Number(read!.getAttribute('y')))
  expect(chart.querySelectorAll('[data-bar="Today"] rect')[0]).toHaveAttribute('height', '46.5')
  expect(screen.getByText('Today')).toBeInTheDocument()
})

it('names each colour with its total, the top of the stack first', () => {
  render(<BarLegend series={series} />)
  const names = screen.getAllByRole('term').map((t) => t.textContent)
  expect(names).toEqual(['Output', 'Cache read'])
  expect(screen.getByText('41.2M')).toBeInTheDocument()
})
