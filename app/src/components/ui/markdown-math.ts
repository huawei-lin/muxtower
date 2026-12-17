import type {} from 'remark-parse'
import type { State, Tokenizer } from 'micromark-util-types'
import type { Processor } from 'unified'

declare module 'micromark-util-types' {
  interface Token {
    literalFormula?: boolean
  }
  interface TokenTypeMap {
    formula: 'formula'
    formulaLine: 'formulaLine'
  }
}

declare module 'mdast' {
  interface RootContentMap {
    formula: Literal & { type: 'formula' }
  }
}

// Look only inside Markdown text. The block parser has already handled indented/fenced code,
// and the inline parser consumes code spans, escapes, autolinks and link destinations itself.
const LIMIT = 4096
const pathOrWord = /[a-zA-Z0-9_$]/

function scanFormula(text: string, start: number) {
  const dollar = text[start] === '$'
  const pair = text.slice(start, start + 2)
  const display = pair === '$$' || pair === '\\['
  if (!dollar && !display && pair !== '\\(') return
  const close = dollar ? (display ? '$$' : '$') : display ? '\\]' : '\\)'
  const from = start + close.length
  if (text[start - 1] === '/') return
  if (dollar && (pathOrWord.test(text[start - 1] ?? '') || (!display && /\s/.test(text[from])))) return

  // Bound lookahead even on a stream of unmatched openers. Never cross code or a link destination.
  for (let i = from; i < text.length && i - from <= LIMIT; i++) {
    const char = text[i]
    if (char === '`' || text.startsWith('](', i) || (!display && (char === '\n' || char === '\r'))) return
    if (text.startsWith(close, i)) {
      const end = i + close.length
      if (text[end] === '/' || (dollar && (text[end] === '{' || text[end] === '('))) return
      if (i === from || (dollar && pathOrWord.test(text[end] ?? ''))) return
      if (close === '$' && /\s/.test(text[i - 1])) return
      if (!text.slice(from, i).trim()) return
      return { end, complete: true }
    }
    if (!dollar && text.startsWith(pair, i)) return
    if (char === '\\') i++ // escaped dollar or backslash
  }
  // While a display block streams in, preserve row separators and other Markdown escapes.
  if (display && text[from] === '\n' && text.length - from <= LIMIT) return { end: text.length, complete: false }
}

function tokenizer(text: string): Tokenizer {
  return function (effects, ok, nok) {
    const start = this.now().offset
    const match = scanFormula(text, start)
    // An unfinished TeX opener is literal, even though Markdown normally drops the backslash.
    const pathEnd = text[start + 2] === '/' && (text.startsWith('\\)', start) || text.startsWith('\\]', start))
    if (!match && !pathEnd && !text.startsWith('\\(', start) && !text.startsWith('\\[', start)) return nok
    const end = match?.end ?? start + 2
    effects.enter('formula', { literalFormula: !match?.complete })
    effects.enter('formulaLine')
    const consume: State = (code) => {
      // An inline context can end sooner than the source string (e.g. at a table-cell boundary).
      const offset = this.now().offset
      if (offset === end) {
        effects.exit('formulaLine')
        effects.exit('formula')
        return ok(code)
      }
      if (code === null || offset > end) return nok(code)
      // Micromark rejoins inline chunks at one leaf token per physical line ending.
      const lineBreak = text[offset] === '\n' || text[offset] === '\r'
      effects.consume(code)
      if (lineBreak) {
        effects.exit('formulaLine')
        effects.enter('formulaLine')
      }
      return consume
    }
    return consume
  }
}

/** A literal node keeps TeX punctuation out of Markdown emphasis and escape handling.
 *  Register only on a processor for a message with possible delimiters. */
export function remarkFormulas(this: Processor, text: string) {
  const data = this.data()
  const formula = { tokenize: tokenizer(text) }
  ;(data.micromarkExtensions ??= []).push({ text: { 36: formula, 92: formula } })
  ;(data.fromMarkdownExtensions ??= []).push({
    enter: {
      formula(token) {
        const value = this.sliceSerialize(token)
        const link = this.stack.some((node) => node.type === 'link' || node.type === 'linkReference')
        this.enter(
          {
            type: 'formula',
            value,
            data: token.literalFormula || link ? undefined : { hName: 'span', hProperties: { dataFormula: value } },
          },
          token,
        )
      },
    },
    exit: {
      formula(token) {
        this.exit(token)
      },
    },
  })
}
