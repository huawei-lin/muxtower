import { render, screen } from '@testing-library/react'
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
