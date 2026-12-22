import { render, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Markdown } from './markdown'

/** The delimited sources of the rendered formulas, as a copy would read them. */
const sources = (container: HTMLElement) => [...container.querySelectorAll('.select-all')].map((node) => node.textContent)

async function formulas(markdown: string, count: number) {
  const view = render(<Markdown>{markdown}</Markdown>)
  await waitFor(() => expect(view.container.querySelectorAll('.katex')).toHaveLength(count))
  expect(view.container.querySelector('.katex-error')).toBeNull()
  return view.container
}

// A line of a display equation can be Markdown block syntax of its own: a lone "=" or "-" underlines a
// setext heading, "- x" and "+ x" start a list, "> x" a quote, "# x" a heading, "***" a rule.
const LINES = ['=', '==', '-', '---', '- x', '+ x', '* x', '1. x', '> 0', '# x', '***', '| x |\n|---|', '    y', '<x']

describe('display math keeps its lines from Markdown', () => {
  it('renders an equation whose "=" stands on a line of its own', async () => {
    const source = '\\[\np(z_{t+\\Delta}\\mid z_t)\n=\n\\int p(z_{t+\\Delta}\\mid z_t,\\mathbf a)\n\\,d\\mathbf a\n\\]'
    const container = await formulas(`真正的分布应该是：\n\n${source}\n\n理论上可以。`, 1)
    expect(container.querySelectorAll('.katex-display')).toHaveLength(1)
    expect(container.querySelector('h1,h2,h3,h4,h5')).toBeNull()
    expect(sources(container)).toEqual([source])
  })

  for (const [open, close] of [
    ['\\[', '\\]'],
    ['$$', '$$'],
  ]) {
    it.each(LINES)(`${open} … ${close} with the line %j`, async (line) => {
      const source = `${open}\na\n${line}\nb\n${close}`
      const view = render(<Markdown>{`Before\n${source}\nAfter`}</Markdown>)
      // Rendered, or where TeX cannot take the line (a "#"), shown as its source: whole either way.
      await waitFor(() => expect(view.container.querySelector('.katex, p > span')).not.toBeNull())
      expect(view.container.textContent).toContain(source)
      expect(view.container.querySelector('h1,h2,h3,h4,h5,ul,ol,blockquote,hr,table,pre')).toBeNull()
      expect(view.container.textContent).toContain('Before')
      expect(view.container.textContent).toContain('After')
    })
  }

  it('interrupts a paragraph inside a list item and a quote', async () => {
    const list = await formulas('- Step\n  \\[\n  a\n  =\n  b\n  \\]\n  Done', 1)
    expect(sources(list)).toEqual(['\\[\na\n=\nb\n\\]'])
    expect(list.querySelector('li')?.textContent).toContain('Done')
    const quote = await formulas('> Step\n> $$\n> a\n> =\n> b\n> $$', 1)
    expect(sources(quote)).toEqual(['$$\na\n=\nb\n$$'])
    expect(quote.querySelector('blockquote .katex-display')).not.toBeNull()
  })

  it('takes text on the delimiter lines', async () => {
    const source = '\\[ x\n=\ny \\]'
    expect(sources(await formulas(source, 1))).toEqual([source])
  })

  it('keeps row separators, spaced or not', async () => {
    const source = '$$\n\\begin{aligned}\na &= 1 \\\\[2pt]\n&\\quad + 2 \\\\\n\\end{aligned}\n$$'
    expect(sources(await formulas(source, 1))).toEqual([source])
  })

  it('reads CRLF line endings', async () => {
    await formulas('\\[\r\na\r\n=\r\nb\r\n\\]\r\n', 1)
  })

  it('stays inside its list item and quote, without their markers', async () => {
    const list = await formulas('1. Step\n\n   \\[\n   a\n   =\n   b\n   \\]\n2. Next', 1)
    expect(list.querySelectorAll('li')).toHaveLength(2)
    expect(list.querySelector('li .katex-display')).not.toBeNull()
    expect(sources(list)).toEqual(['\\[\na\n=\nb\n\\]'])
    const quote = await formulas('> \\[\n> a\n> =\n> b\n> \\]\n\nAfter', 1)
    expect(quote.querySelector('blockquote .katex-display')).not.toBeNull()
    expect(sources(quote)).toEqual(['\\[\na\n=\nb\n\\]'])
  })

  it('shows a block still streaming in as its source, not as headings', () => {
    const { container } = render(<Markdown>{'\\[\np(z)\n=\n\\int'}</Markdown>)
    expect(container.textContent).toContain('\\[\np(z)\n=\n\\int')
    expect(container.querySelector('h1,h2,h3,h4,h5')).toBeNull()
    // Plain text, not a formula handed to KaTeX.
    expect(container.querySelector('span')).toBeNull()
  })

  it('leaves what is no display block to Markdown', async () => {
    // An unmatched opener never reaches across a blank line or into code.
    const open = render(<Markdown>{'$$\nshell\n\nTitle\n=\n\n$$'}</Markdown>)
    expect(open.container.querySelector('h3')?.textContent).toBe('Title')
    const fenced = render(<Markdown>{'$$\n```sh\necho $$\n```'}</Markdown>)
    expect(fenced.container.querySelector('pre')?.textContent).toContain('echo $$')
    expect(fenced.container.querySelector('.select-all')).toBeNull()
    // Text after the closing delimiter: an inline formula in its paragraph, as before.
    const after = await formulas('$$a$$ and $$b$$ are equal.', 2)
    expect(after.textContent).toContain('are equal.')
    // Lines that only lazily continue a quote: its paragraph, as Markdown reads them.
    const lazy = await formulas('> $$\na\n$$', 1)
    expect(lazy.querySelector('blockquote .katex')).not.toBeNull()
  })
})
