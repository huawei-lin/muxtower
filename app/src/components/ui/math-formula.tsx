import { lazy, Suspense } from 'react'
import { cn } from '@/lib/cn'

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
          <span className={cn('max-w-full overflow-x-auto', props.display ? 'block' : '-m-0.5 inline-block align-middle')}>
            {/* KaTeX's invisible spacers stick out a few pixels: clipped here, or the scroller above shows scrollbars for
                them. The padding (its margin takes it back) keeps strokes that lean out of the formula's box. */}
            <span className={cn('relative inline-block w-max min-w-full overflow-clip align-top', !props.display && 'p-0.5')}>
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
