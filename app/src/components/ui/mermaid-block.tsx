import { Check, Code2, Copy, Eye, Maximize2 } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { cn } from '@/lib/cn'
import { copyText } from './copy-button'
import { ImageViewer } from './image-viewer'
import { Spinner } from './indicators'
import { focusRing } from './styles'

const COPIED_MS = 1500
const ACTION_BUTTON = `inline-flex h-7 items-center gap-1 rounded-md border border-border bg-surface px-2 text-xs text-fg-muted hover:text-fg ${focusRing} [&_svg]:size-3.5`

type MermaidModule = typeof import('mermaid')
let mermaidLoader: Promise<MermaidModule> | null = null
const loadMermaid = () => (mermaidLoader ??= import('mermaid'))

/** Observes `<html data-theme>` so diagrams re-render cleanly when switching light and dark themes. */
function useDarkTheme(): boolean {
  const read = () => typeof document !== 'undefined' && document.documentElement.dataset.theme === 'dark'
  const [dark, setDark] = useState(read)
  useEffect(() => {
    if (typeof document === 'undefined' || typeof MutationObserver === 'undefined') return
    const observer = new MutationObserver(() => setDark(read()))
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => observer.disconnect()
  }, [])
  return dark
}

/** Lazy-loaded Mermaid diagram block (` ```mermaid `). Keeps Mermaid out of the main bundle until a
 *  conversation actually renders a diagram; falls back cleanly to the raw source on parse errors. */
export function MermaidBlock({ code }: { code: string }) {
  const dark = useDarkTheme()
  const rawId = useId()
  const [svg, setSvg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [showCode, setShowCode] = useState(false)
  const [viewerOpen, setViewerOpen] = useState(false)
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    if (!copied) return
    const timer = setTimeout(() => setCopied(false), COPIED_MS)
    return () => clearTimeout(timer)
  }, [copied])

  useEffect(() => {
    let active = true
    const id = `mmd-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}-${dark ? 'd' : 'l'}`
    setError(null)
    void loadMermaid()
      .then(async ({ default: mermaid }) => {
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: 'strict',
          theme: dark ? 'dark' : 'default',
        })
        const result = await mermaid.render(id, code)
        if (active) setSvg(result.svg)
      })
      .catch((err: unknown) => {
        if (active) {
          setSvg(null)
          setError(err instanceof Error ? err.message : 'Diagram could not be rendered')
        }
      })
    return () => {
      active = false
    }
  }, [code, dark, rawId])

  const copy = async () => {
    if (code && (await copyText(code))) setCopied(true)
  }

  return (
    <div className="min-w-0 overflow-hidden rounded-md border border-border bg-surface-muted">
      <div className="flex items-center justify-between gap-2 border-b border-border bg-surface px-2.5 py-1.5">
        <span className="font-mono text-xs text-fg-muted">mermaid</span>
        <div className="flex items-center gap-1">
          {svg ? (
            <>
              <button
                type="button"
                onClick={() => setShowCode((v) => !v)}
                aria-label={showCode ? 'Show diagram' : 'Show source'}
                className={ACTION_BUTTON}
              >
                {showCode ? <Eye aria-hidden /> : <Code2 aria-hidden />}
                <span>{showCode ? 'Diagram' : 'Code'}</span>
              </button>
              <button type="button" onClick={() => setViewerOpen(true)} aria-label="Expand diagram" className={ACTION_BUTTON}>
                <Maximize2 aria-hidden />
              </button>
            </>
          ) : null}
          <button
            type="button"
            onClick={() => void copy()}
            aria-label={copied ? 'Copied' : 'Copy code'}
            className={cn(ACTION_BUTTON, copied && 'text-success')}
          >
            {copied ? <Check aria-hidden /> : <Copy aria-hidden />}
          </button>
        </div>
      </div>

      {showCode || error ? (
        <div className="min-w-0">
          {error ? <p className="border-b border-border px-2.5 py-1 text-xs text-fg-muted">Diagram syntax could not be rendered.</p> : null}
          <pre className="overflow-x-auto p-2.5 font-mono text-xs leading-snug">
            <code>{code}</code>
          </pre>
        </div>
      ) : svg ? (
        <div
          className="flex max-w-full items-center justify-center overflow-x-auto bg-surface p-3 [&_svg]:h-auto [&_svg]:max-w-full"
          // Rendered by Mermaid with securityLevel: 'strict'.
          dangerouslySetInnerHTML={{ __html: svg }}
        />
      ) : (
        <div className="flex items-center gap-2 p-3 text-xs text-fg-muted">
          <Spinner className="size-3.5" />
          <span>Rendering diagram…</span>
        </div>
      )}

      {svg ? (
        <ImageViewer
          count={1}
          index={viewerOpen ? 0 : null}
          onIndexChange={() => undefined}
          onClose={() => setViewerOpen(false)}
          title={() => 'Mermaid diagram'}
          slide={() => (
            <div
              className="flex max-h-[70dvh] max-w-full items-center justify-center overflow-auto rounded-md bg-surface p-4 [&_svg]:max-h-[65dvh] [&_svg]:max-w-full"
              dangerouslySetInnerHTML={{ __html: svg }}
            />
          )}
        />
      ) : null}
    </div>
  )
}
