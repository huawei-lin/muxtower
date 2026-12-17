import { lazy, Suspense } from 'react'

type Formula = { source: string; tex: string; display: boolean }

function Source({ source }: Formula) {
  return <span className="whitespace-pre-wrap wrap-anywhere">{source}</span>
}

// The inline recovery script sees vite:preloadError before the import rejects.
// Share the rejection itself: Safari can omit the failing URL.
declare global {
  interface Window {
    mathImport?: { error?: unknown }
  }
}

const Rendered = lazy(async () => {
  const pending: { error?: unknown } = {}
  window.mathImport = pending
  try {
    const { renderMath } = await import('./katex-render')
    return {
      default: function Equation(props: Formula) {
        const html = renderMath(props.tex, props.display)
        if (!html) return <Source {...props} />
        return (
          <span className={props.display ? 'block max-w-full overflow-x-auto' : 'inline-block max-w-full overflow-x-auto align-middle'}>
            <span className="relative inline-block w-max min-w-full align-top">
              {/* Native copy and SelectionAction both read the original delimiters and whitespace once. */}
              <span aria-hidden="true" className="absolute inset-0 overflow-clip text-transparent whitespace-pre select-all">
                {props.source}
              </span>
              <span className="pointer-events-none select-none" dangerouslySetInnerHTML={{ __html: html }} />
            </span>
          </span>
        )
      },
    }
  } catch (error) {
    pending.error = error
    return { default: Source }
  } finally {
    delete window.mathImport
  }
})

export function MathFormula(props: Formula) {
  if (props.tex.length > 4096) return <Source {...props} />
  return (
    <Suspense fallback={<Source {...props} />}>
      <Rendered {...props} />
    </Suspense>
  )
}
