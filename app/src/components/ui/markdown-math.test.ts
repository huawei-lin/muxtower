import { describe, expect, it } from 'vitest'
import { inlineMarkdownImagePaths, localImagePath, normalizeMath, sanitizeLatex } from './markdown-math'

describe('normalizeMath', () => {
  it('normalizes inline $...$, \\(...\\), display \\[...\\], and single-line $$...$$', () => {
    expect(normalizeMath('Energy $E = mc^2$ here.')).toBe('Energy $$E = mc^2$$ here.')
    expect(normalizeMath('公式$a^2+b^2=c^2$结果')).toBe('公式$$a^2+b^2=c^2$$结果')
    expect(normalizeMath('Inline \\(x + y\\) works.')).toBe('Inline $$x + y$$ works.')
    expect(normalizeMath('Before \\[\\int_0^1 x\\,dx\\] after')).toBe('Before \n\n$$\n\\int_0^1 x\\,dx\n$$\n after')
    expect(normalizeMath('$$a^2 + b^2 = c^2$$')).toBe('$$\na^2 + b^2 = c^2\n$$')
  })

  it('preserves list and blockquote indentation on standalone display math blocks', () => {
    expect(normalizeMath('2. item:\n\n   $$\\nabla_z V_\\phi = z$$\n\n   after $\\psi_\\phi$')).toBe(
      '2. item:\n\n   $$\n   \\nabla_z V_\\phi = z\n   $$\n\n   after $$\\psi_\\phi$$',
    )
    expect(normalizeMath('> $$E = mc^2$$')).toBe('> $$\n> E = mc^2\n> $$')
  })

  it('escapes unescaped &, %, #, _, and ^ inside \\text{...} and % in inline math without breaking aligned environments', () => {
    expect(sanitizeLatex('\\text{A & B, 95% #1 proj_in a^b}')).toBe('\\text{A \\& B, 95\\% \\#1 proj\\_in a\\textasciicircum{}b}')
    expect(sanitizeLatex('\\text{for $x_1 > 0$ & 100%}')).toBe('\\text{for $x_1 > 0$ \\& 100\\%}')
    expect(sanitizeLatex('(95%) + 5%')).toBe('(95\\%) + 5\\%')
    expect(sanitizeLatex('\\begin{aligned} a &= \\text{A & B} \\\\ c &= d \\end{aligned}')).toBe(
      '\\begin{aligned} a &= \\text{A \\& B} \\\\ c &= d \\end{aligned}',
    )
  })

  it('escapes unescaped pipes inside math in GFM table rows and keeps \\[...\\] inline in tables', () => {
    const tbl = '| Case | Formula |\n| --- | --- |\n| cond | $P(y | x)$ & $\\|z\\|^2$ |\n| bracket | \\[|a| + \\text{x | y}\\] |'
    expect(normalizeMath(tbl)).toBe(
      '| Case | Formula |\n| --- | --- |\n| cond | $$P(y \\vert x)$$ & $$\\|z\\|^2$$ |\n| bracket | $$\\vert a\\vert + \\text{x \\textbar{} y}$$ |',
    )
    expect(normalizeMath('$$a = b +\nc = d$$')).toBe('$$\na = b +\nc = d\n$$')
  })

  it('leaves currency, shell variables, inline code, and fenced code blocks untouched', () => {
    expect(normalizeMath('Costs $10 to $20 today.')).toBe('Costs $10 to $20 today.')
    expect(normalizeMath('Range is $10-$20 or $5/$10.')).toBe('Range is $10-$20 or $5/$10.')
    expect(normalizeMath('Env $HOME and $PATH or $HOME/$PATH.')).toBe('Env $HOME and $PATH or $HOME/$PATH.')
    expect(normalizeMath('Use `$E = mc^2$` and `\\(x\\)` in code.')).toBe('Use `$E = mc^2$` and `\\(x\\)` in code.')
    const fenced = '```sh\necho $HOME\n$$not math$$\n\\(x\\)\n```'
    expect(normalizeMath(fenced)).toBe(fenced)
  })
})

describe('localImagePath and inlineMarkdownImagePaths', () => {
  it('extracts local paths and file:/// URIs while ignoring web and data URLs', () => {
    expect(localImagePath('/srv/a.png')).toBe('/srv/a.png')
    expect(localImagePath('file:///srv/a.png')).toBe('/srv/a.png')
    expect(localImagePath('~/shots/b.webp')).toBe('~/shots/b.webp')
    expect(localImagePath('https://example.com/a.png')).toBeNull()
    expect(localImagePath('data:image/png;base64,AAA')).toBeNull()

    const reply = '![a](/srv/a.png) ![b](file:///srv/b.png) ![c](out/c.webm) ![web](https://example.com/d.png)'
    expect([...inlineMarkdownImagePaths(reply)]).toEqual(['/srv/a.png', '/srv/b.png', 'out/c.webm'])
  })
})
