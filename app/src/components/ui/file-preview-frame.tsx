import { memo } from 'react'
import { cn } from '@/lib/cn'
import { ink, look } from './intents'

const MAX_CSV_ROWS = 500

/** Parses RFC-4180 CSV/TSV text into rows of cells (capped at `maxRows` rows for fast rendering). */
export function parseDelimited(text: string, delimiter: ',' | '\t', maxRows = MAX_CSV_ROWS): { rows: string[][]; truncated: boolean } {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let inQuotes = false
  let truncated = false

  for (let i = 0; i < text.length; i++) {
    const ch = text[i]!
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          cell += '"'
          i++
        } else {
          inQuotes = false
        }
      } else {
        cell += ch
      }
      continue
    }
    if (ch === '"' && cell.length === 0) {
      inQuotes = true
    } else if (ch === delimiter) {
      row.push(cell)
      cell = ''
    } else if (ch === '\r' || ch === '\n') {
      if (ch === '\r' && text[i + 1] === '\n') i++
      row.push(cell)
      cell = ''
      if (row.length > 1 || row[0] !== '') {
        if (rows.length >= maxRows) {
          truncated = true
          break
        }
        rows.push(row)
      }
      row = []
    } else {
      cell += ch
    }
  }
  if (!truncated && (cell.length > 0 || row.length > 0)) {
    row.push(cell)
    if (rows.length >= maxRows) truncated = true
    else rows.push(row)
  }
  return { rows, truncated }
}

/** Sandboxed iframe for rendering HTML artifacts: `allow-scripts` WITHOUT `allow-same-origin` gives an opaque
 *  null origin so interactive charts and pages work while remaining completely isolated from the app's origin,
 *  tokens, and storage. */
export const HtmlPreviewFrame = memo(function HtmlPreviewFrame({
  html,
  title,
  fullscreen = false,
  hidden = false,
}: {
  html: string
  title: string
  fullscreen?: boolean
  hidden?: boolean
}) {
  return (
    <iframe
      title={title}
      srcDoc={html}
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      className={cn(
        look.frame,
        'w-full flex-1 bg-surface',
        fullscreen
          ? 'h-full min-h-0'
          : 'min-h-[min(60dvh,calc(80dvh-8.5rem))] group-data-[sized=true]/dialog:h-full group-data-[sized=true]/dialog:min-h-0',
        hidden && 'hidden',
      )}
    />
  )
})

/** Embedded PDF preview frame. */
export const PdfPreviewFrame = memo(function PdfPreviewFrame({
  src,
  title,
  fullscreen = false,
}: {
  src: string
  title: string
  fullscreen?: boolean
}) {
  return (
    <iframe
      title={title}
      src={src}
      className={cn(
        look.frame,
        'w-full flex-1 bg-surface-muted',
        fullscreen
          ? 'h-full min-h-0'
          : 'min-h-[min(60dvh,calc(80dvh-8.5rem))] group-data-[sized=true]/dialog:h-full group-data-[sized=true]/dialog:min-h-0',
      )}
    />
  )
})

/** Scrollable table view for CSV and TSV artifacts. */
export function CsvPreviewTable({ text, delimiter }: { text: string; delimiter: ',' | '\t' }) {
  const { rows, truncated } = parseDelimited(text, delimiter)
  const [head, ...body] = rows
  if (!head) return <p className={ink.quiet}>Empty table.</p>
  return (
    <div className="flex flex-col gap-2">
      <div className={cn(look.frame, 'overflow-x-auto')}>
        <table className="min-w-full border-collapse text-xs">
          <thead>
            <tr>
              {head.map((cell, i) => (
                <th key={i} className="border-r border-b border-border bg-surface-muted px-2 py-1 text-left font-medium last:border-r-0">
                  {cell}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {body.map((cells, r) => (
              <tr key={r} className="border-b border-border last:border-b-0">
                {head.map((_, c) => (
                  <td key={c} className="border-r border-border px-2 py-1 align-top last:border-r-0">
                    {cells[c] ?? ''}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {truncated ? <p className={ink.meta}>Showing the first {MAX_CSV_ROWS} rows. Use Download for the full file.</p> : null}
    </div>
  )
}

const MAX_LINE_NODES = 5000

/** Plain text / source preview with per-line `data-line` markers (up to 5,000 lines) so `#L5-L42` links can
 *  scroll to and highlight the exact target lines. */
export function TextLinesPreview({ text }: { text: string }) {
  const lines = text.split('\n')
  if (lines.length > MAX_LINE_NODES) {
    return <pre className={cn(look.output, 'overflow-x-auto p-3 break-words whitespace-pre-wrap')}>{text}</pre>
  }
  return (
    <pre
      className={cn(
        look.output,
        'overflow-x-auto p-3 break-words whitespace-pre-wrap [&_[data-preview-highlight=true]]:rounded-sm [&_[data-preview-highlight=true]]:bg-accent/15',
      )}
    >
      {lines.map((line, i) => (
        <div key={i} data-line={i + 1} data-line-end={i + 1} className="min-h-[1.25em]">
          {line || '\n'}
        </div>
      ))}
    </pre>
  )
}
