import katex from 'katex'
import 'katex/dist/katex.min.css'

// KaTeX marks commands denied by trust in the error colour even with throwOnError.
// Keep the whole expression as source in that case too.
const unsupported = 'var(--katex-unsupported)'

export function renderMath(tex: string, display: boolean) {
  try {
    const html = katex.renderToString(tex, {
      displayMode: display,
      trust: false,
      strict: 'error',
      throwOnError: true,
      errorColor: unsupported,
      maxExpand: 500,
      maxSize: 20,
    })
    return html.includes(unsupported) ? null : html
  } catch {
    return null
  }
}
