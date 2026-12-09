// Preprocesses LLM math delimiters and extracts local Markdown image references in linear time.
// Supports $...$, $$...$$, \(...\), and \[...\] while leaving code blocks, inline code, currency ($10 to $20),
// and shell variables ($HOME/$PATH) untouched.

const ALNUM = /[A-Za-z0-9]/
const SPACE = /\s/

/** Cheap check before running math normalization or KaTeX plugins. */
export const hasMathSyntax = (text: string): boolean => text.includes('$') || text.includes('\\(') || text.includes('\\[')

/** Cheap check before running syntax highlighting on code blocks. */
export const hasCodeFence = (text: string): boolean => text.includes('```') || text.includes('~~~')

const isEscaped = (text: string, index: number): boolean => {
  let slashes = 0
  for (let i = index - 1; i >= 0 && text[i] === '\\'; i--) slashes++
  return slashes % 2 === 1
}

/** Finds the closing `$` for a Pandoc-style single-dollar inline math span starting at `open` (the `$` index),
 *  or -1 if this `$` is currency / shell variable / unmatched. */
function findInlineDollarClose(text: string, open: number): number {
  const prev = open > 0 ? text[open - 1]! : ''
  const next = open + 1 < text.length ? text[open + 1]! : ''
  if (!next || next === '$' || SPACE.test(next) || ALNUM.test(prev)) return -1
  for (let i = open + 1; i < text.length; i++) {
    const ch = text[i]!
    if (ch === '\n') return -1
    if (ch === '\\') {
      i++
      continue
    }
    if (ch === '$') {
      if (text[i + 1] === '$') return -1
      const before = text[i - 1]!
      const after = i + 1 < text.length ? text[i + 1]! : ''
      if (SPACE.test(before) || (after && ALNUM.test(after))) return -1
      return i
    }
  }
  return -1
}

/** Finds an unescaped `close` delimiter (`\\)` or `\\]`) starting at `from`, skipping `\\` escapes. */
function findLatexClose(text: string, from: number, close: string, allowNewline: boolean): number {
  for (let i = from; i < text.length - 1; i++) {
    const ch = text[i]!
    if (!allowNewline && ch === '\n') return -1
    if (ch === '\\') {
      if (text.startsWith(close, i)) return i
      i++
    }
  }
  return -1
}

const TEXT_COMMANDS = new Set([
  'text',
  'textbf',
  'textit',
  'textrm',
  'textsf',
  'texttt',
  'textnormal',
  'textup',
  'textsl',
  'textsc',
  'mbox',
  'hbox',
  'operatorname',
])

const TABLE_SEP = /^\s*(?:>\s*)*(?:\|?\s*:?-{1,}:?\s*(?:\|\s*:?-{1,}:?\s*)+\|?|\|\s*:?-{1,}:?\s*\|)\s*$/

/** Finds line-start byte offsets that belong to GFM tables (skipping fenced code blocks). */
function findTableLines(text: string): Set<number> | null {
  if (!text.includes('|')) return null
  const lines: { start: number; text: string; fenced: boolean }[] = []
  let fence: { char: string; len: number } | null = null
  let pos = 0

  while (pos <= text.length) {
    const nl = text.indexOf('\n', pos)
    const end = nl === -1 ? text.length : nl
    const line = text.slice(pos, end)
    let fenced = fence !== null
    let lead = 0
    while (lead < line.length && lead < 3 && line[lead] === ' ') lead++
    const ch = line[lead]
    if (ch === '`' || ch === '~') {
      let run = lead
      while (run < line.length && line[run] === ch) run++
      const len = run - lead
      if (len >= 3) {
        const rest = line.slice(run)
        if (!fence) {
          if (ch === '~' || !rest.includes('`')) {
            fence = { char: ch, len }
            fenced = true
          }
        } else if (fence.char === ch && len >= fence.len && rest.trim() === '') {
          fence = null
          fenced = true
        }
      }
    }
    lines.push({ start: pos, text: line, fenced })
    if (nl === -1) break
    pos = nl + 1
  }

  let tableLines: Set<number> | null = null
  for (let i = 1; i < lines.length; i++) {
    const cur = lines[i]!
    const prev = lines[i - 1]!
    if (cur.fenced || prev.fenced) continue
    if (!TABLE_SEP.test(cur.text)) continue
    if (!prev.text.includes('|') || prev.text.trim() === '') continue
    tableLines ??= new Set()
    tableLines.add(prev.start)
    tableLines.add(cur.start)
    for (let j = i + 1; j < lines.length; j++) {
      const row = lines[j]!
      if (row.fenced || row.text.trim() === '' || !row.text.includes('|')) break
      tableLines.add(row.start)
    }
  }
  return tableLines
}

/** Escapes common LLM typos inside LaTeX math and text-mode commands (`\text{A & B}`, `\text{proj_in}`,
 *  `\text{a^b}`, `$95%$`, unescaped `|` inside GFM table cells) that otherwise cause KaTeX parse errors,
 *  silent comment truncation, or shattered table rows, while preserving alignment tabs (`&`) inside
 *  `\begin{...}` environments and nested `$...$` math mode. */
export function sanitizeLatex(latex: string, opts?: { inTable?: boolean; isMultiLine?: boolean }): string {
  const inTable = Boolean(opts?.inTable)
  const isMultiLine = Boolean(opts?.isMultiLine)
  if (!latex.includes('\\') && !latex.includes('&') && !latex.includes('%') && !(inTable && latex.includes('|'))) return latex
  const out: string[] = []
  let envDepth = 0
  let i = 0

  while (i < latex.length) {
    const ch = latex[i]!
    if (ch === '\\') {
      let j = i + 1
      while (j < latex.length && /[A-Za-z]/.test(latex[j]!)) j++
      const cmd = latex.slice(i + 1, j)
      if (TEXT_COMMANDS.has(cmd)) {
        let brace = j
        while (brace < latex.length && latex[brace] === ' ') brace++
        if (latex[brace] === '{') {
          out.push(latex.slice(i, brace + 1))
          i = brace + 1
          let depth = 1
          let inInnerMath = false
          while (i < latex.length && depth > 0) {
            const c = latex[i]!
            if (c === '\\' && i + 1 < latex.length) {
              out.push(c, latex[i + 1]!)
              i += 2
              continue
            }
            if (c === '$') {
              inInnerMath = !inInnerMath
              out.push(c)
              i++
              continue
            }
            if (c === '{') {
              depth++
              out.push(c)
              i++
              continue
            }
            if (c === '}') {
              depth--
              out.push(c)
              i++
              continue
            }
            if (!inInnerMath) {
              if (c === '&' || c === '%' || c === '#' || c === '_') out.push('\\', c)
              else if (c === '^') out.push('\\textasciicircum{}')
              else if (inTable && c === '|') out.push('\\textbar{}')
              else out.push(c)
            } else if (inTable && c === '|') {
              out.push(/[A-Za-z]/.test(latex[i + 1] ?? '') ? '\\vert ' : '\\vert')
            } else {
              out.push(c)
            }
            i++
          }
          continue
        }
      }
      if (j > i + 1) {
        if (cmd === 'begin' && latex[j] === '{') envDepth++
        else if (cmd === 'end' && latex[j] === '{' && envDepth > 0) envDepth--
        out.push(latex.slice(i, j))
        i = j
        continue
      }
      if (i + 1 < latex.length) {
        out.push(ch, latex[i + 1]!)
        i += 2
        continue
      }
    }
    if (ch === '&' && envDepth === 0) out.push('\\&')
    else if (ch === '%' && (!isMultiLine || /[0-9]/.test(latex[i - 1] ?? ''))) out.push('\\%')
    else if (inTable && ch === '|') out.push(/[A-Za-z]/.test(latex[i + 1] ?? '') ? '\\vert ' : '\\vert')
    else out.push(ch)
    i++
  }

  return out.join('')
}

/** Checks if an unclosed `$$` opened with inline text closes on a later line before a blank line. */
function hasFollowingDoubleDollar(text: string, from: number): boolean {
  for (let i = from; i < text.length - 1; i++) {
    if (text[i] === '\n' && text[i + 1] === '\n') return false
    if (text[i] === '$' && text[i + 1] === '$' && !isEscaped(text, i)) return true
  }
  return false
}

/** Normalizes `\[...\]`, `\(...\)`, standalone `$$...$$`, and Pandoc-safe `$...$` into `remark-math`'s
 *  double-dollar syntax (`singleDollarTextMath: false`), preserving list/blockquote indentation, keeping
 *  GFM table rows intact, and skipping fenced code blocks and inline code spans. */
export function normalizeMath(text: string): string {
  if (!hasMathSyntax(text)) return text
  const tableLines = findTableLines(text)
  const out: string[] = []
  let i = 0
  let curLineStart = 0
  let lineStart = true
  let linePrefix = ''
  let fence: { char: string; len: number } | null = null
  let displayBuf: { parts: string[]; trailingNewline: boolean; prefix: string } | null = null

  while (i < text.length) {
    // Track fenced code blocks (``` or ~~~) at line starts.
    if (lineStart && displayBuf === null) {
      let lead = i
      while (lead < text.length && lead - i < 3 && text[lead] === ' ') lead++
      const ch = text[lead]
      if (ch === '`' || ch === '~') {
        let end = lead
        while (end < text.length && text[end] === ch) end++
        const len = end - lead
        if (len >= 3) {
          const lineEnd = text.indexOf('\n', end)
          const stop = lineEnd === -1 ? text.length : lineEnd + 1
          if (!fence) {
            const info = text.slice(end, lineEnd === -1 ? text.length : lineEnd)
            if (ch === '~' || !info.includes('`')) fence = { char: ch, len }
          } else if (fence.char === ch && len >= fence.len && text.slice(end, lineEnd === -1 ? text.length : lineEnd).trim() === '') {
            fence = null
          }
          out.push(text.slice(i, stop))
          i = stop
          curLineStart = i
          lineStart = true
          linePrefix = ''
          continue
        }
      }
      if (fence) {
        const lineEnd = text.indexOf('\n', i)
        const stop = lineEnd === -1 ? text.length : lineEnd + 1
        out.push(text.slice(i, stop))
        i = stop
        curLineStart = i
        lineStart = true
        linePrefix = ''
        continue
      }
    }

    const ch = text[i]!
    if (ch === '\n') {
      if (displayBuf !== null) displayBuf.parts.push(ch)
      else out.push(ch)
      i++
      curLineStart = i
      lineStart = true
      linePrefix = ''
      continue
    }

    // Inside an already-open multi-line `$$` display math block: buffer until its closing `$$`, then sanitize.
    if (displayBuf !== null) {
      if (ch === '$' && text[i + 1] === '$' && !isEscaped(text, i)) {
        const body = sanitizeLatex(displayBuf.parts.join(''), { isMultiLine: true })
        out.push(body, displayBuf.trailingNewline ? `\n${displayBuf.prefix}$$` : '$$')
        displayBuf = null
        i += 2
        lineStart = false
        continue
      }
      displayBuf.parts.push(ch)
      if (lineStart && ch !== ' ' && ch !== '\t' && ch !== '>') lineStart = false
      i++
      continue
    }

    // Skip inline code spans (`...`).
    if (ch === '`') {
      let ticks = i
      while (ticks < text.length && text[ticks] === '`') ticks++
      const marker = text.slice(i, ticks)
      const close = text.indexOf(marker, ticks)
      if (close !== -1) {
        const stop = close + marker.length
        out.push(text.slice(i, stop))
        i = stop
        lineStart = false
        continue
      }
      out.push(marker)
      i = ticks
      lineStart = false
      continue
    }

    const inTable = tableLines !== null && tableLines.has(curLineStart)

    // LaTeX display math: \[ ... \]
    if (ch === '\\' && text[i + 1] === '[' && !isEscaped(text, i)) {
      const close = findLatexClose(text, i + 2, '\\]', !inTable)
      if (close !== -1) {
        const raw = text.slice(i + 2, close).trim()
        const body = sanitizeLatex(raw, { inTable, isMultiLine: raw.includes('\n') })
        if (body) {
          if (inTable) {
            out.push(`$$${body.replace(/\s*\n\s*/g, ' ')}$$`)
          } else {
            const prefix = lineStart ? linePrefix : ''
            const lines = body
              .split('\n')
              .map((l) => `${prefix}${l.trim()}`)
              .join('\n')
            out.push(`${lineStart ? '' : '\n\n'}$$\n${lines}\n${prefix}$$\n`)
          }
          i = close + 2
          lineStart = false
          continue
        }
      }
    }

    // LaTeX inline math: \( ... \)
    if (ch === '\\' && text[i + 1] === '(' && !isEscaped(text, i)) {
      const close = findLatexClose(text, i + 2, '\\)', false)
      if (close !== -1) {
        const body = sanitizeLatex(text.slice(i + 2, close).trim(), { inTable })
        if (body) {
          out.push(`$$${body}$$`)
          i = close + 2
          lineStart = false
          continue
        }
      }
    }

    // Double-dollar math:
    // - Standalone opening `$$` starts a multi-line display math block.
    // - Standalone single-line `$$...$$` becomes display math (`$$\n<prefix>...\n<prefix>$$`), keeping list/quote indent.
    // - Multi-line `$$expr\n...$$` starting at lineStart normalizes to a clean display math block.
    // - Inline `$$...$$` on a line with surrounding text (or in a table cell) stays inline and gets sanitized.
    if (ch === '$' && text[i + 1] === '$' && !isEscaped(text, i)) {
      const lineEnd = text.indexOf('\n', i + 2)
      const stop = lineEnd === -1 ? text.length : lineEnd
      const rest = text.slice(i + 2, stop)
      if (lineStart && !inTable && rest.trim() === '') {
        displayBuf = { parts: [], trailingNewline: false, prefix: linePrefix }
        out.push('$$')
        i += 2
        lineStart = false
        continue
      }
      if (lineStart && !inTable && rest.trimEnd().endsWith('$$') && rest.trim().length > 2) {
        const trimmed = rest.trimEnd()
        const body = sanitizeLatex(trimmed.slice(0, -2).trim())
        if (body && !body.includes('$$')) {
          out.push(`$$\n${linePrefix}${body}\n${linePrefix}$$`)
          i = stop
          lineStart = false
          continue
        }
      }
      const inlineClose = rest.indexOf('$$')
      if (inlineClose > 0) {
        const body = sanitizeLatex(rest.slice(0, inlineClose), { inTable })
        out.push(`$$${body}$$`)
        i = i + 2 + inlineClose + 2
        lineStart = false
        continue
      }
      if (lineStart && !inTable && rest.trim() !== '' && lineEnd !== -1 && hasFollowingDoubleDollar(text, lineEnd + 1)) {
        displayBuf = { parts: [`${linePrefix}${rest.trim()}`], trailingNewline: true, prefix: linePrefix }
        out.push('$$\n')
        i = stop
        lineStart = false
        continue
      }
      out.push('$$')
      i += 2
      lineStart = false
      continue
    }

    // Pandoc-safe single-dollar inline math: $...$
    if (ch === '$' && !isEscaped(text, i)) {
      const close = findInlineDollarClose(text, i)
      if (close !== -1) {
        const body = sanitizeLatex(text.slice(i + 1, close), { inTable })
        out.push(`$$${body}$$`)
        i = close + 1
        lineStart = false
        continue
      }
    }

    out.push(ch)
    if (lineStart) {
      if (ch === ' ' || ch === '\t' || ch === '>') linePrefix += ch
      else lineStart = false
    }
    i++
  }

  if (displayBuf !== null) out.push(displayBuf.parts.join(''))
  return out.join('')
}

/** Normalizes a Markdown image `src` to a local path when it is a local path or `file:///` URI; null for web/data URLs. */
export function localImagePath(src: string): string | null {
  const trimmed = src.trim()
  if (!trimmed) return null
  if (trimmed.slice(0, 8).toLowerCase() === 'file:///') {
    const path = trimmed.slice(7)
    return path.includes(':') ? null : path
  }
  return trimmed.includes(':') ? null : trimmed
}

const MARKDOWN_IMAGE = /!\[[^[\]\n]*\]\(\s*<?([^()\s<>]+)>?(?:\s+"[^"]*")?\s*\)/g

/** Local image/video paths embedded via Markdown `![alt](path)` in `text` (used to avoid duplicating them under a reply). */
export function inlineMarkdownImagePaths(text: string | null | undefined): Set<string> {
  const paths = new Set<string>()
  if (!text || !text.includes('![')) return paths
  for (const match of text.matchAll(MARKDOWN_IMAGE)) {
    const path = localImagePath(match[1] ?? '')
    if (path) paths.add(path)
  }
  return paths
}
