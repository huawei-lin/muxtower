import { render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { Markdown } from './markdown'

const parses = vi.hoisted(() => ({ count: 0 }))
vi.mock('react-markdown', async (actual) => {
  const real = (await actual<typeof import('react-markdown')>()).default
  return {
    default: (options: Parameters<typeof real>[0]) => {
      parses.count += 1
      return real(options)
    },
  }
})

it('parses a text once, however often it is drawn', () => {
  const { unmount } = render(<Markdown>{'**Once** only, please.'}</Markdown>)
  unmount()
  render(
    <>
      <Markdown>{'**Once** only, please.'}</Markdown>
      <Markdown>{'**Once** only, please.'}</Markdown>
    </>,
  )
  expect(screen.getAllByText('Once')).toHaveLength(2)
  expect(parses.count).toBe(1)
  render(<Markdown>{'Another *text*.'}</Markdown>)
  expect(parses.count).toBe(2)
})

it('renders aligned rows and inline math with the original delimited sources for copying', async () => {
  const inline = '\\(\\frac{a}{b}\\)'
  const aligned = '\\[\n\\begin{aligned}\nx &= 1 \\\\\ny &= 2\n\\end{aligned}\n\\]'
  const { container } = render(<Markdown>{'比例为' + inline + '。\n\n' + aligned}</Markdown>)
  await waitFor(() => expect(container.querySelectorAll('.katex')).toHaveLength(2))
  expect(container.querySelectorAll('.katex-display')).toHaveLength(1)
  expect([...container.querySelectorAll('.select-all')].map((node) => node.textContent)).toEqual([inline, aligned])
})
