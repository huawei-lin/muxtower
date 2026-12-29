import { createRoot } from 'react-dom/client'
import { Markdown } from '@/components/ui/markdown'
// Loaded up front: a cold dev server bundles KaTeX when it first meets it, too late for a formula's own lazy import.
import '@/components/ui/katex-render'
import '@/styles/tokens.css'

const inline = [
  'E_\\theta',
  'z_t',
  'P_t',
  'P_{t_0}',
  'f_\\phi',
  '\\pi_\\psi',
  '\\mathcal{L}_{\\mathrm{roll}}',
  'E',
  'x^2',
  'x^{y^{z^2}}',
  '\\frac{a}{b}',
  '\\dfrac{\\sum_i x_i}{\\sqrt{y}}',
  '\\hat{\\mathbf{z}}_{t+1}',
  '\\sum_{i=1}^{N} x_i',
  '\\sqrt{\\frac{a}{b}}',
  '\\begin{pmatrix} a & b \\\\ c & d \\end{pmatrix}',
  '\\not= f',
  '\\int_0^\\infty',
]
const long = Array.from({ length: 40 }, (_, i) => 'x_{' + i + '}').join(' + ')
// Formulas inside other boxes that scroll sideways: they must not make those show a scrollbar either.
const table = '| Name | Symbol |\n| --- | --- |\n' + inline.map((tex) => '| Encoder | $' + tex + '$ |').join('\n')
const text = [
  ...inline.map((tex) => 'Encoder $' + tex + '$ is **frozen $' + tex + '$ here**.'),
  table,
  '- Item $E_\\theta$\n\n> Quote $z_t$',
  'Long $' + long + '$ end.',
  ...['E_\\theta', '\\sum_{i=1}^{N} \\frac{x_i}{y}', 'a = b \\tag{1}', long].map((tex) => '$$\n' + tex + '\n$$'),
].join('\n\n')
createRoot(document.getElementById('root')!).render(<Markdown>{text}</Markdown>)
