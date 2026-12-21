import { render } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { Markdown } from './markdown'

vi.mock('./math-formula', () => ({
  MathFormula: ({ source, tex, display }: { source: string; tex: string; display: boolean }) => (
    <span data-tex={tex} data-display={display}>
      {source}
    </span>
  ),
}))

function parse(text: string) {
  const { container } = render(<Markdown>{text}</Markdown>)
  const formulas = [...container.querySelectorAll<HTMLElement>('[data-tex]')]
  return { container, formulas, sources: formulas.map((el) => el.textContent) }
}

it('recognizes inline math next to Chinese and preserves TeX escapes and subscripts', () => {
  const { container, sources } = parse('**结果**为$x_1 * y_2$，以及 \\(\\frac{a}{b}\\) 或 $\\$2 + x$.')
  expect(sources).toEqual(['$x_1 * y_2$', '\\(\\frac{a}{b}\\)', '$\\$2 + x$'])
  expect(container.querySelector('strong')).toHaveTextContent('结果')
})

it('supports both display styles within paragraphs, lists and quotes', () => {
  const { formulas } = parse('Before $$E=mc^2$$ after\n\n- \\[\n  \\int_0^1 x\\,dx\n  \\]\n\n> $$\n> a=b+c\n> $$')
  expect(formulas.map((el) => el.dataset.tex?.trim())).toEqual(['E=mc^2', '\\int_0^1 x\\,dx', 'a=b+c'])
  expect(formulas.every((el) => el.dataset.display === 'true')).toBe(true)
  expect(formulas[1].closest('li')).toBeTruthy()
  expect(formulas[2].closest('blockquote')).toBeTruthy()
})

it('keeps GFM tables and task lists intact', () => {
  const { container, sources } = parse('| A | B |\n|---|---|\n| $x$ | \\(y^2\\) |\n\n- [x] $z$')
  expect(sources).toEqual(['$x$', '\\(y^2\\)', '$z$'])
  expect(container.querySelectorAll('td')).toHaveLength(2)
  expect(container.querySelector('input')).toBeChecked()
})

it('never reinterprets code, links, or paths', () => {
  const { container, sources } = parse(
    '    echo $x$\n\n`$x$`\n\n```sh\necho \\(z\\)\n```\n\n[file](https://example.com/$x$/a) [$label$](p) /tmp/$x$/a',
  )
  expect(sources).toEqual([])
  expect([...container.querySelectorAll('code')].map((el) => el.textContent?.trim())).toEqual(['echo $x$', '$x$', 'echo \\(z\\)'])
  expect(container.querySelector('a')).toHaveAttribute('href', 'https://example.com/$x$/a')
})

it.each([
  'echo $(date):$(whoami) and /tmp/\\(foo\\)/x',
  'Costs $10 to $20, $5/$10, $10-$20.',
  'echo $HOME $PATH $HOME/$PATH $(date) $$',
  'path/to/$file$/x https://example.com/$x$/a',
  '\\[\n\\begin{aligned}\nx &= 1 \\\\\ny &= 2',
  '$$\n\\{x\\} + y',
  'Incomplete $x_1 + 2',
  'Incomplete \\(x+1',
  'Incomplete \\[x+1',
  '$$\nx + y',
])('leaves literal text alone: %s', (text) => {
  const { container, sources } = parse(text)
  expect(sources).toEqual([])
  expect(container.textContent).toBe(text)
})

it('keeps aligned equations as one literal, including row separators and delimiters', () => {
  const tex = '\n\\begin{aligned}\na_1 &= b_1 + c_1 \\\\\na_2 &= b_2 - c_2\n\\end{aligned}\n'
  for (const [open, close] of [
    ['\\[', '\\]'],
    ['$$', '$$'],
  ]) {
    const source = open + tex + close
    const { formulas, sources } = parse(source)
    expect(sources).toEqual([source])
    expect(formulas[0].dataset.tex).toBe(tex)
    expect(formulas[0].dataset.display).toBe('true')
  }
})

it('does not interpret escaped delimiters, GFM footnote spans or raw HTML as math', () => {
  const { container, sources } = parse('Escaped \\$x\\$ and \\\\(y\\\\) [^1]\n\n[^1]: <span data-formula="x">Example</span>')
  expect(sources).toEqual([])
  expect(container.querySelector('.footnotes')).toHaveTextContent('Example')
})

it('keeps the formula in its own cell even on an incomplete table row', () => {
  const { container, sources } = parse('A | B | C\n---|---|---\n$x | y$ | $z$')
  expect(sources).toEqual(['$z$'])
  expect(container.querySelectorAll('td')).toHaveLength(3)
})

it('does not pair across Markdown boundaries or parse an oversized formula', () => {
  const { sources } = parse('$unfinished\n\nends$ and `$z$`\n\n$$' + 'x'.repeat(4097) + '$$')
  expect(sources).toEqual([])
})

it('keeps URL punctuation inside TeX and the offsets of math after a CJK autolink', () => {
  const formula = '$\\text{https://example.com/a（注）}$'
  const { container, sources } = parse('📚 **https://example.com/a**（说明） ' + formula + ' $x_1$')
  expect(container.querySelectorAll('a')).toHaveLength(1)
  expect(container.querySelector('strong a')).toHaveAttribute('href', 'https://example.com/a')
  expect(sources).toEqual([formula, '$x_1$'])
})
