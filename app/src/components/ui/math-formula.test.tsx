import { render, waitFor } from '@testing-library/react'
import { expect, it } from 'vitest'
import { MathFormula } from './math-formula'
import { renderMath } from './katex-render'

it('keeps the source selectable and the typeset math separate inside prose', async () => {
  const source = '$ x^2 $'
  const { container } = render(
    <p>
      See <MathFormula source={source} tex="x^2" display={false} />
    </p>,
  )
  expect(container.textContent).toBe('See ' + source)
  await waitFor(() => expect(container.querySelector('.select-none .katex math')).not.toBeNull())
  expect(container.querySelector('.select-all')?.textContent).toBe(source)
  expect(container.querySelector('.katex-display')).toBeNull()
})

it('scrolls display math locally and returns to literal source when the formula becomes invalid', async () => {
  const { container, rerender } = render(<MathFormula source="$$x$$" tex="x" display />)
  await waitFor(() => expect(container.querySelector('.overflow-x-auto .katex-display')).not.toBeNull())
  for (const tex of ['\\frac{<img>}', 'x'.repeat(4097)]) {
    const source = '$$\n' + tex + '\n$$'
    rerender(<MathFormula source={source} tex={tex} display />)
    expect(container.textContent).toBe(source)
    expect(container.querySelector('img, .katex')).toBeNull()
  }
})

it.each(['\\includegraphics{https://example.com/a}', '\\href{https://example.com}{x}', '\\def\\loop{\\loop}\\loop'])(
  'falls back for untrusted or runaway input %s',
  (tex) => expect(renderMath(tex, false)).toBeNull(),
)
