import type { Link, Parent, Root, RootContent } from 'mdast'
import type { Plugin } from 'unified'

// Letters are legal in hosts and paths. Only split at prose punctuation or a matching
// Markdown closer immediately before CJK text.
const punctuation = /[，。！？、；：（）【】《》「」『』“”‘’…]/u
const nextUrl = /(?<=[，、；：（【《「『“‘])(?=(?:https?:\/\/|www\.)[\p{L}\p{N}])/iu
const opening = /(?<![\\*_~])(\*\*?|__?|~~)$/
const closing = /(\*\*?|__?|~~)(?=[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}])/u

function bareParts(node: Link) {
  const [label] = node.children
  // Explicit and angle links have a delimiter before their label, even when URL and
  // label agree. GFM's fallback www links have no positions on either node.
  if (node.children.length !== 1 || label?.type !== 'text' || node.position?.start.offset !== label.position?.start.offset) return
  const text = label.value
  if (!/^(?:https?:\/\/|www\.)/i.test(text) || node.url !== href(text)) return
  // Check the entire literal before looking for a second URL. A query, fragment or
  // userinfo can contain what looks like another link.
  if (/[?#@\\]/.test(text) || (!punctuation.test(text) && !closing.test(text))) return
  const parts = text.split(nextUrl)
  // Only repair paths. Even a full-width comma or ideographic dot can be part of
  // a hostname. Never shorten an authority or turn part of one into a second link.
  for (const part of parts) {
    const url = href(part)
    const path = url.indexOf('/', url.indexOf('://') + 3)
    if (path < 0 || punctuation.test(url.slice(0, path)) || closing.test(url.slice(0, path))) return
  }
  return parts
}

function href(text: string) {
  return /^www\./i.test(text) ? 'http://' + text : text
}

function link(value: string): Link {
  return { type: 'link', url: href(value), children: [{ type: 'text', value }] }
}

function split(parent: Parent, source: string) {
  const out: RootContent[] = []
  for (const node of parent.children) {
    const parts = node.type === 'link' && bareParts(node)
    if (!parts) {
      if ('children' in node && node.type !== 'link' && node.type !== 'linkReference') split(node, source)
      out.push(node)
      continue
    }
    const start = node.position?.start.offset
    const prior = out.at(-1)
    // Inspect at most two delimiters and their escape, in the same UTF-16 offsets as mdast.
    const marker = start === undefined ? undefined : opening.exec(source.slice(Math.max(0, start - 3), start))?.[1]
    // GFM can swallow several links into one. Walk disjoint pieces instead of
    // repeatedly splicing the paragraph or reparsing its source.
    for (const [index, part] of parts.entries()) {
      const end = part.search(punctuation)
      const closer = index === 0 && marker ? closing.exec(part) : null
      const stop = closer && marker && closer[1] === marker ? closer.index + marker.length : end
      const value = stop < 0 ? part : part.slice(0, stop)
      const rest = part.slice(value.length)
      if (!index && marker && prior?.type === 'text' && prior.value.endsWith(marker) && value.endsWith(marker)) {
        const prefix = prior.value.slice(0, -marker.length)
        if (prefix) out[out.length - 1] = { type: 'text', value: prefix }
        else out.pop()
        const type = marker === '~~' ? 'delete' : marker.length === 2 ? 'strong' : 'emphasis'
        out.push({ type, children: [link(value.slice(0, -marker.length))] })
      } else if (rest.includes('/') || (rest.length > 1 && /\P{ASCII}/u.test(value))) {
        // Keep internal punctuation in Unicode paths such as /中文，标题.
        out.push(link(part))
        continue
      } else out.push(link(value))
      if (rest) out.push({ type: 'text', value: rest })
    }
  }
  parent.children = out
}

/** Recover boundaries after Markdown has isolated code, explicit links and formulas. */
export const remarkCjkAutolink: Plugin<[], Root> = () => (tree, file) => {
  const source = String(file)
  if (/(?:https?:\/\/|www\.)/i.test(source)) split(tree, source)
}
