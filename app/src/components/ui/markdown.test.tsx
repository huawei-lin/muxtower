import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { Markdown } from './markdown'
import { MarkdownImageContext } from './markdown-image'

const parses = vi.hoisted(() => ({ count: 0 }))
vi.mock('react-markdown', async (actual) => {
  const real = await actual<typeof import('react-markdown')>()
  return {
    ...real,
    default: (options: Parameters<typeof real.default>[0]) => {
      parses.count += 1
      return real.default(options)
    },
  }
})

const mermaidRender = vi.hoisted(() =>
  vi.fn(async (_id: string, code: string) => {
    if (code.includes('BROKEN')) throw new Error('syntax error')
    return { svg: '<svg data-testid="mermaid-svg"><text>Flow</text></svg>' }
  }),
)
vi.mock('mermaid', () => ({
  default: {
    initialize: vi.fn(),
    render: mermaidRender,
  },
}))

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

describe('rich Markdown rendering', () => {
  it('renders inline and display LaTeX formulas with KaTeX while leaving currency plain', () => {
    const { container } = render(
      <Markdown>
        {'Inline $E = mc^2$ and \\(\\alpha + \\beta\\).\n\n\\[\\sum_{i=1}^{n} i = \\frac{n(n+1)}{2}\\]\n\nCosts $10 to $20.'}
      </Markdown>,
    )
    expect(container.querySelectorAll('.katex').length).toBeGreaterThanOrEqual(3)
    expect(container.querySelector('.katex-display')).not.toBeNull()
    expect(screen.getByText('Costs $10 to $20.')).toBeInTheDocument()
  })

  it('renders indented display math inside numbered lists without leaking into following prose', () => {
    const { container } = render(
      <Markdown>
        {
          '2. **Gradient** (`grad_z`):\n\n   $$\\nabla_z V_\\phi = (z - \\mu) + \\alpha z + \\nabla_z \\psi_\\phi(z \\mid c)$$\n\n   Following prose with $\\psi_\\phi$ and `torch.autograd.grad`.\n3. **Stage 2** with $\\mu_\\phi(c)$.'
        }
      </Markdown>,
    )
    expect(container.querySelector('.katex-error')).toBeNull()
    expect(container.querySelector('.katex-display')).not.toBeNull()
    expect(container.querySelectorAll('.katex').length).toBe(3)
    expect(screen.getByText('torch.autograd.grad')).toBeInTheDocument()
  })

  it('renders formulas containing unescaped &, %, _, and ^ inside \\text{...} and % in inline math without KaTeX errors', () => {
    const { container } = render(
      <Markdown>
        {
          '- Head: $V_\\phi(z \\mid c) = \\underbrace{\\frac{1}{2}\\|z - \\mu_\\phi(c)\\|^2}_{\\tilde{V}_\\phi(z \\mid c)\\text{（局部生成 & 验算能量 95% proj_in a^b）}} + \\underbrace{b_\\phi(c)}_{\\text{全局停机基线}}$ and $(95%) + 5%$'
        }
      </Markdown>,
    )
    expect(container.querySelector('.katex-error')).toBeNull()
    expect(container.querySelectorAll('.katex')).toHaveLength(2)
    expect(container.textContent).toContain('95%')
  })

  it('renders <br> and safe HTML formatting tags in tables and prose while keeping unsafe/unknown tags literal', () => {
    const { container } = render(
      <Markdown>
        {
          '| Item | Details |\n| --- | --- |\n| Breaks | line1<br>line2<br/>line3<br />$P(y | x)$ |\n| Lists | <ul><li>first</li><li>second</li></ul> |\n\nH<sub>2</sub>O, x<sup>2</sup>, <kbd>Ctrl</kbd>+<kbd>C</kbd>, <mark>hi</mark>, <u>under</u>.\n\n<details>\n<summary>More info</summary>\n\nHidden **bold** body.\n\n</details>\n\nUse `<br>`, &lt;br&gt;, <session_id>, Vec<T>, and <script>alert(1)</script>.'
        }
      </Markdown>,
    )
    expect(container.querySelectorAll('td br')).toHaveLength(3)
    expect(container.querySelectorAll('tbody tr')).toHaveLength(2)
    expect(container.querySelectorAll('td ul li')).toHaveLength(2)
    expect(container.querySelector('.katex-error')).toBeNull()
    expect(container.querySelector('td .katex')).not.toBeNull()
    expect(container.querySelector('sub')?.textContent).toBe('2')
    expect(container.querySelector('sup')?.textContent).toBe('2')
    expect(container.querySelectorAll('kbd')).toHaveLength(2)
    expect(container.querySelector('mark')?.textContent).toBe('hi')
    expect(container.querySelector('u')?.textContent).toBe('under')
    expect(container.querySelector('details summary')?.textContent).toBe('More info')
    expect(container.querySelector('details strong')?.textContent).toBe('bold')
    expect(container.querySelector('script')).toBeNull()
    expect(container.textContent).toContain('<session_id>')
    expect(container.textContent).toContain('Vec<T>')
    expect(container.textContent).toContain('<script>alert(1)</script>')
    expect(container.querySelector('code')?.textContent).toBe('<br>')
  })

  it('preserves GFM task list classes and keeps footnote anchors in-page', () => {
    const { container } = render(
      <Markdown>{'- [x] done\n- [ ] todo\n\nSee note[^1] and [ext](https://example.com).\n\n[^1]: Footnote text.'}</Markdown>,
    )
    const list = container.querySelector('ul')
    expect(list?.className).toContain('contains-task-list')
    expect(list?.className).toContain('space-y-0.5')
    const footnoteLink = container.querySelector('a[href^="#"]')
    expect(footnoteLink).not.toBeNull()
    expect(footnoteLink).not.toHaveAttribute('target', '_blank')
    expect(screen.getByRole('link', { name: 'ext' })).toHaveAttribute('target', '_blank')
  })

  it('highlights fenced code blocks and labels their language without polluting copied code', () => {
    const { container } = render(<Markdown>{'```ts\nconst answer: number = 42\n```\n\n```diff\n-old\n+new\n```'}</Markdown>)
    expect(screen.getByText('ts')).toBeInTheDocument()
    expect(screen.getByText('diff')).toBeInTheDocument()
    expect(container.querySelector('.hljs-keyword')).not.toBeNull()
    expect(container.querySelector('.hljs-addition')).not.toBeNull()
    expect(container.querySelector('.hljs-deletion')).not.toBeNull()
  })

  it('renders Mermaid diagrams lazily with a source toggle and falls back on syntax errors', async () => {
    render(<Markdown>{'```mermaid\ngraph TD\n  A-->B\n```'}</Markdown>)
    expect(await screen.findByTestId('mermaid-svg')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show source' }))
    expect(screen.getByText(/A-->B/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show diagram' }))
    expect(screen.getByTestId('mermaid-svg')).toBeInTheDocument()

    render(<Markdown>{'```mermaid\nBROKEN\n```'}</Markdown>)
    await waitFor(() => expect(screen.getByText('Diagram syntax could not be rendered.')).toBeInTheDocument())
    expect(screen.getByText('BROKEN')).toBeInTheDocument()
  })

  it('renders external images with zoom and fallback, and delegates local images to MarkdownImageContext', () => {
    render(<Markdown>{'![Chart](https://example.com/chart.png)'}</Markdown>)
    const img = screen.getByRole('img', { name: 'Chart' })
    expect(img).toHaveAttribute('src', 'https://example.com/chart.png')
    fireEvent.click(img)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    fireEvent.error(img)
    expect(screen.queryByRole('img', { name: 'Chart' })).toBeNull()

    render(
      <MarkdownImageContext.Provider value={({ src, alt }) => <span data-testid="custom-img">{`${alt}:${src}`}</span>}>
        <Markdown>{'![Plot](file:///srv/plot.png)'}</Markdown>
      </MarkdownImageContext.Provider>,
    )
    expect(screen.getByTestId('custom-img')).toHaveTextContent('Plot:file:///srv/plot.png')
  })
})
