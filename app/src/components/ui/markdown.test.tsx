import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { Markdown } from './markdown'
import { inlineMarkdownImagePaths, localImagePath, MarkdownImageContext } from './markdown-image'

const parses = vi.hoisted(() => ({ count: 0 }))
vi.mock('react-markdown', async (actual) => {
  const mod = await actual<typeof import('react-markdown')>()
  return {
    ...mod,
    default: (options: Parameters<typeof mod.default>[0]) => {
      parses.count += 1
      return mod.default(options)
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

it('delegates local Markdown images through MarkdownImageContext and falls back cleanly when unresolved', () => {
  const { rerender } = render(
    <MarkdownImageContext.Provider value={({ src, alt }) => <span data-custom-img={src}>{alt}</span>}>
      <Markdown>{'See ![Diagram](/tmp/diagram.png) and ![Chart](file:///tmp/chart.png)'}</Markdown>
    </MarkdownImageContext.Provider>,
  )
  expect(screen.getByText('Diagram')).toHaveAttribute('data-custom-img', '/tmp/diagram.png')
  expect(screen.getByText('Chart')).toHaveAttribute('data-custom-img', 'file:///tmp/chart.png')

  rerender(<Markdown>{'Missing ![Local](/tmp/missing.png)'}</Markdown>)
  expect(screen.queryByRole('img')).toBeNull()
  expect(screen.getByText('Local')).toBeInTheDocument()
})

it('renders external Markdown images with zoom and falls back on load error', () => {
  render(<Markdown>{'![Logo](https://example.com/logo.png)'}</Markdown>)
  const img = screen.getByRole('img', { name: 'Logo' })
  expect(img).toHaveAttribute('src', 'https://example.com/logo.png')
  fireEvent.error(img)
  expect(screen.queryByRole('img', { name: 'Logo' })).toBeNull()
  expect(screen.getByText('Logo')).toBeInTheDocument()
})

it('normalizes local image paths and extracts inline Markdown image paths', () => {
  expect(localImagePath('/srv/a.png')).toBe('/srv/a.png')
  expect(localImagePath('file:///srv/a.png')).toBe('/srv/a.png')
  expect(localImagePath('https://example.com/a.png')).toBeNull()
  expect([...inlineMarkdownImagePaths('Look ![a](file:///srv/a.png) and ![b](docs/b.png) and ![c](https://x.test/c.png)')]).toEqual([
    '/srv/a.png',
    'docs/b.png',
  ])
})
