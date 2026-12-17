import type { Processor } from 'unified'

type Code = number | null
type State = (code: Code) => State | undefined

interface Construct {
  name?: string
  tokenize: (this: unknown, effects: Effects, ok: State, nok: State) => State
  previous?: (this: unknown, code: Code) => boolean
  partial?: boolean
}

interface Effects {
  check: (construct: Construct | Construct[], ok: State, nok?: State) => State
  attempt: (construct: Construct | Construct[], ok: State, nok?: State) => State
  [key: string]: unknown
}

interface MicromarkExtension {
  text?: Record<number | string, Construct | Construct[] | undefined>
}

const AUTOLINK_CONSTRUCTS = new Set(['protocolAutolink', 'wwwAutolink'])

/** CJK scripts and full-width/CJK punctuation that never belong inside a bare GFM autolink literal.
 *  Without treating these as autolink boundaries, `micromark-extension-gfm-autolink-literal` keeps scanning
 *  past closing emphasis markers (`**https://example.com**（注）`) and swallows both the `**` and the CJK text. */
export function isCjkAutolinkBoundary(code: Code): boolean {
  if (code === null || code < 0x2014) return false
  return (
    code === 0x2014 || // —
    (code >= 0x2018 && code <= 0x201f) || // ‘’“”
    code === 0x2026 || // …
    (code >= 0x3000 && code <= 0x312f) || // CJK punctuation, Hiragana, Katakana, Bopomofo
    (code >= 0x3400 && code <= 0x4dbf) || // CJK Unified Ideographs Extension A
    (code >= 0x4e00 && code <= 0x9fff) || // CJK Unified Ideographs
    (code >= 0xac00 && code <= 0xd7af) || // Hangul Syllables
    (code >= 0xf900 && code <= 0xfaff) || // CJK Compatibility Ideographs
    (code >= 0xfe30 && code <= 0xfe4f) || // CJK Compatibility Forms
    (code >= 0xff00 && code <= 0xffef) || // Halfwidth and Fullwidth Forms (（），。：！？…)
    (code >= 0x20000 && code <= 0x2fa1f) // CJK Extensions B–F
  )
}

const wrappedStates = new WeakSet<State>()

function wrapConstruct(construct: Construct): Construct {
  const originalPrevious = construct.previous
  return {
    ...construct,
    previous:
      construct.name === 'wwwAutolink' && originalPrevious
        ? function (this: unknown, code: Code) {
            return isCjkAutolinkBoundary(code) || originalPrevious.call(this, code)
          }
        : originalPrevious,
    tokenize(this: unknown, effects: Effects, ok: State, nok: State) {
      let realCode: Code = null
      let exited = false
      const resume =
        (target: State): State =>
        (code) => {
          exited = true
          return target(code === null && realCode !== null ? realCode : code)
        }
      const wrapState = (state: State): State => {
        if (wrappedStates.has(state)) return state
        const wrapped: State = (code) => {
          if (isCjkAutolinkBoundary(code)) {
            realCode = code
            const next = state(null)
            return exited || !next ? next : wrapState(next)
          }
          realCode = null
          const next = state(code)
          return exited || !next ? next : wrapState(next)
        }
        wrappedStates.add(wrapped)
        return wrapped
      }
      const wrapInner = (inner: Construct | Construct[]) => (Array.isArray(inner) ? inner.map(wrapConstruct) : wrapConstruct(inner))
      const bridge = (inner: State): State => {
        const bridged: State = (code) => inner(code === null && realCode !== null ? realCode : code)
        wrappedStates.add(bridged)
        return bridged
      }
      const wrappedEffects: Effects = Object.create(effects, {
        check: {
          value: (inner: Construct | Construct[], innerOk: State, innerNok?: State) =>
            bridge(effects.check(wrapInner(inner), innerOk, innerNok)),
        },
        attempt: {
          value: (inner: Construct | Construct[], innerOk: State, innerNok?: State) =>
            bridge(effects.attempt(wrapInner(inner), innerOk, innerNok)),
        },
      })
      return wrapState(construct.tokenize.call(this, wrappedEffects, resume(ok), resume(nok)))
    },
  }
}

function patchExtension(extension: MicromarkExtension): MicromarkExtension {
  if (!extension.text) return extension
  let changed = false
  const text: Record<number | string, Construct | Construct[] | undefined> = { ...extension.text }
  for (const [key, entry] of Object.entries(text)) {
    if (!entry) continue
    if (Array.isArray(entry)) {
      if (entry.some((c) => c.name && AUTOLINK_CONSTRUCTS.has(c.name))) {
        text[key] = entry.map((c) => (c.name && AUTOLINK_CONSTRUCTS.has(c.name) ? wrapConstruct(c) : c))
        changed = true
      }
    } else if (entry.name && AUTOLINK_CONSTRUCTS.has(entry.name)) {
      text[key] = wrapConstruct(entry)
      changed = true
    }
  }
  return changed ? { ...extension, text } : extension
}

interface MdastNode {
  type: string
  url?: string
  value?: string
  children?: MdastNode[]
}

function splitCjkSuffix(text: string): [string, string] | null {
  for (let i = 0; i < text.length;) {
    const cp = text.codePointAt(i)!
    if (isCjkAutolinkBoundary(cp)) {
      let cut = i
      while (cut > 0 && '?!.,:*_~"\';'.includes(text[cut - 1]!)) cut--
      if (cut === 0) return null
      return [text.slice(0, cut), text.slice(cut)]
    }
    i += cp > 0xffff ? 2 : 1
  }
  return null
}

function trimAutolinkNodes(node: MdastNode): void {
  const children = node.children
  if (!children) return
  for (let i = 0; i < children.length; i++) {
    const child = children[i]!
    if (
      child.type === 'link' &&
      typeof child.url === 'string' &&
      child.children?.length === 1 &&
      child.children[0]!.type === 'text' &&
      typeof child.children[0]!.value === 'string'
    ) {
      const text = child.children[0]!.value
      const prefix = child.url === text ? '' : child.url === `http://${text}` ? 'http://' : null
      if (prefix !== null) {
        const split = splitCjkSuffix(text)
        if (split) {
          const [kept, rest] = split
          child.url = prefix + kept
          child.children[0]!.value = kept
          children.splice(i + 1, 0, { type: 'text', value: rest })
          i++
          continue
        }
      }
    }
    trimAutolinkNodes(child)
  }
}

/** Remark plugin placed after `remarkGfm`: terminates GFM protocol and `www.` autolink literals before CJK
 *  characters and full-width punctuation so emphasis markers like `**https://example.com**（注）` parse cleanly. */
export function remarkCjkAutolink(this: Processor) {
  const data = this.data() as { micromarkExtensions?: MicromarkExtension[] }
  if (data.micromarkExtensions) {
    data.micromarkExtensions = data.micromarkExtensions.map(patchExtension)
  }
  return (tree: MdastNode) => {
    trimAutolinkNodes(tree)
  }
}
