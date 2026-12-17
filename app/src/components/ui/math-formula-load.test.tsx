import { act, render } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { MathFormula } from './math-formula'

vi.mock('./katex-render', () => {
  throw new Error('offline')
})

it('keeps the exact source when the lazy module is unavailable', async () => {
  const source = '$ x $'
  const { container } = render(<MathFormula source={source} tex="x" display={false} />)
  await act(() => vi.dynamicImportSettled())
  expect(container.textContent).toBe(source)
})
