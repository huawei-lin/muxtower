import type {} from 'remark-parse'
import type { Construct, State, Tokenizer } from 'micromark-util-types'
import type { Processor } from 'unified'

declare module 'micromark-util-types' {
  interface Token {
    literalFormula?: boolean
  }
  interface TokenTypeMap {
    displayFormula: 'displayFormula'
    displayFormulaData: 'displayFormulaData'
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

const rendered = (value: string) => ({ hName: 'span', hProperties: { dataFormula: value } })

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

const isLineEnding = (code: number | null) => code !== null && code < -2
const isSpace = (code: number | null) => code === 32 || code === -2 || code === -1

/** The next line of the same containers: not one that only lazily continues a quote or list item. */
const nextLine: Construct = {
  partial: true,
  tokenize(effects, ok, nok) {
    const parser = this.parser
    const now = () => this.now()
    const lineStart: State = (code) => (parser.lazy[now().line] ? nok(code) : ok(code))
    return (code) => {
      effects.enter('lineEnding')
      effects.consume(code)
      effects.exit('lineEnding')
      return lineStart
    }
  },
}

/** `\[ … \]` or `$$ … $$` that starts a line and ends one, taken whole before Markdown reads its lines:
 *  a lone "=" or "-" would otherwise underline a heading, and "- x" or "> x" start a list or a quote.
 *  Like the inline form it stops at code, and it never crosses a blank line. */
const displayBlock: Construct = {
  name: 'displayFormula',
  concrete: true,
  tokenize(effects, ok, nok) {
    let dollar = false
    let length = 0
    let content = false
    let openerAlone: boolean | undefined
    let inData = false
    const consume = (code: number) => {
      if (!inData) effects.enter('displayFormulaData')
      inData = true
      length++
      effects.consume(code)
    }
    const endData = () => {
      if (inData) effects.exit('displayFormulaData')
      inData = false
    }

    const start: State = (code) => {
      dollar = code === 36
      effects.enter('displayFormula')
      consume(code!)
      return opener
    }
    const opener: State = (code) => {
      if (code !== (dollar ? 36 : 91)) return nok(code)
      consume(code!)
      length = 0
      return body
    }
    const body: State = (code) => {
      if (code === null) {
        // Still streaming in: an opener on a line of its own keeps what follows as its source.
        if (!openerAlone) return nok(code)
        endData()
        effects.exit('displayFormula').literalFormula = true
        return ok(code)
      }
      if (length > LIMIT || code === 96) return nok(code)
      if (isLineEnding(code)) {
        openerAlone ??= !content
        endData()
        return effects.attempt(nextLine, lineStart, nok)(code)
      }
      if (dollar && code === 36) {
        consume(code)
        return dollarClose
      }
      if (code === 92) {
        content = true
        consume(code)
        return escaped
      }
      if (!isSpace(code)) content = true
      consume(code)
      return body
    }
    const lineStart: State = (code) => {
      if (isSpace(code)) {
        consume(code!)
        return lineStart
      }
      return isLineEnding(code) ? nok(code) : body(code)
    }
    const escaped: State = (code) => {
      if (!dollar && code === 93) {
        consume(code)
        return content ? closed : nok
      }
      if (!dollar && code === 91) return nok(code)
      if (code === null || isLineEnding(code)) return body(code)
      consume(code)
      return body
    }
    const dollarClose: State = (code) => {
      if (code !== 36) {
        content = true
        return body(code)
      }
      consume(code)
      return content ? closed : nok
    }
    // Only spaces may follow the closing delimiter: anything else is an inline formula in a paragraph.
    const closed: State = (code) => {
      endData()
      effects.exit('displayFormula')
      return trailing(code)
    }
    const trailing: State = (code) => {
      if (isSpace(code)) {
        effects.enter('whitespace')
        effects.consume(code)
        effects.exit('whitespace')
        return trailing
      }
      return code === null || isLineEnding(code) ? ok(code) : nok(code)
    }
    return start
  },
}

/** A literal node keeps TeX punctuation out of Markdown emphasis and escape handling.
 *  Register only on a processor for a message with possible delimiters. */
export function remarkFormulas(this: Processor, text: string) {
  const data = this.data()
  const formula = { tokenize: tokenizer(text) }
  ;(data.micromarkExtensions ??= []).push({ flow: { 36: displayBlock, 92: displayBlock }, text: { 36: formula, 92: formula } })
  ;(data.fromMarkdownExtensions ??= []).push({
    enter: {
      // A block of its own is a paragraph holding the one formula, as when it is written between blank lines.
      displayFormula(token) {
        this.enter({ type: 'paragraph', children: [] }, token)
        const value = this.sliceSerialize(token)
        this.enter({ type: 'formula', value, data: token.literalFormula ? undefined : rendered(value) }, token)
      },
      formula(token) {
        const value = this.sliceSerialize(token)
        const link = this.stack.some((node) => node.type === 'link' || node.type === 'linkReference')
        this.enter({ type: 'formula', value, data: token.literalFormula || link ? undefined : rendered(value) }, token)
      },
    },
    exit: {
      displayFormula(token) {
        this.exit(token)
        this.exit(token)
      },
      formula(token) {
        this.exit(token)
      },
    },
  })
}
