// Transforms strictly allowlisted, attribute-free HTML tags commonly emitted by LLMs inside Markdown
// (such as `<br>` inside GFM tables, `<sub>`/`<sup>`/`<kbd>`, and `<details>`/`<summary>`) into real
// MDAST nodes while keeping unsafe or unknown HTML (`<script>`, `<img onerror=...>`, `<session_id>`,
// `Vec<T>`) untouched as visible literal text.

interface MdNode {
  type: string
  value?: string
  children?: MdNode[]
  data?: {
    hName?: string
    hProperties?: Record<string, unknown>
  }
}

const BR_TAG = /^<br\s*\/?>$/i
const HR_TAG = /^<hr\s*\/?>$/i
const BR_SPLIT = /(<br\s*\/?>)/i

// Bare formatting tags (strictly no attributes -> zero XSS surface) that LLMs frequently emit in Markdown
// tables and prose. Matched pairs wrap their already-parsed MDAST children; unmatched tags stay literal text.
const PAIRED_OPEN = /^<(sub|sup|kbd|u|mark|del|s|ins|b|strong|i|em|code|ul|ol|li|p)>$/i
const PAIRED_CLOSE = /^<\/(sub|sup|kbd|u|mark|del|s|ins|b|strong|i|em|code|ul|ol|li|p)>$/i

// Collapsible `<details>` blocks: only the boolean `open` attribute is permitted.
const DETAILS_FULL = /^<details(\s+open)?>\s*(?:<summary>([\s\S]*?)<\/summary>)?([\s\S]*?)<\/details>$/i
const DETAILS_OPEN = /^<details(\s+open)?>(?:\s*<summary>([\s\S]*?)<\/summary>)?$/i
const SUMMARY_ONLY = /^<summary>([\s\S]*?)<\/summary>$/i
const DETAILS_CLOSE = /^<\/details>$/i

function splitBrText(raw: string): MdNode[] {
  const parts = raw.split(BR_SPLIT)
  const nodes: MdNode[] = []
  for (const part of parts) {
    if (!part) continue
    if (BR_TAG.test(part)) nodes.push({ type: 'break' })
    else nodes.push({ type: 'text', value: part })
  }
  return nodes
}

function makeDetails(open: boolean, summary: string | undefined, bodyChildren: MdNode[]): MdNode {
  const children: MdNode[] = []
  if (summary !== undefined) {
    children.push({
      type: 'safeHtml',
      data: { hName: 'summary' },
      children: splitBrText(summary.trim()),
    })
  }
  children.push(...bodyChildren)
  return {
    type: 'safeHtml',
    data: { hName: 'details', hProperties: open ? { open: true } : {} },
    children,
  }
}

function transformDetails(children: MdNode[]): MdNode[] {
  const out: MdNode[] = []
  for (let i = 0; i < children.length; i++) {
    const node = children[i]!
    if (node.type === 'html' && typeof node.value === 'string') {
      const trimmed = node.value.trim()
      const full = DETAILS_FULL.exec(trimmed)
      if (full) {
        const body = (full[3] ?? '').trim()
        const bodyNodes: MdNode[] = body
          ? body
              .split(/\n{2,}/)
              .map((part) => part.trim())
              .filter(Boolean)
              .map((part) => ({ type: 'paragraph', children: splitBrText(part) }))
          : []
        out.push(makeDetails(Boolean(full[1]), full[2], bodyNodes))
        continue
      }

      const openMatch = DETAILS_OPEN.exec(trimmed)
      if (openMatch) {
        let depth = 1
        let closeIdx = -1
        for (let j = i + 1; j < children.length; j++) {
          const cur = children[j]!
          if (cur.type !== 'html' || typeof cur.value !== 'string') continue
          const val = cur.value.trim()
          if (DETAILS_FULL.test(val)) continue
          if (DETAILS_OPEN.test(val)) depth++
          else if (DETAILS_CLOSE.test(val)) {
            depth--
            if (depth === 0) {
              closeIdx = j
              break
            }
          }
        }
        if (closeIdx !== -1) {
          let inner = children.slice(i + 1, closeIdx)
          let summary = openMatch[2]
          if (summary === undefined && inner[0]?.type === 'html' && typeof inner[0].value === 'string') {
            const sumMatch = SUMMARY_ONLY.exec(inner[0].value.trim())
            if (sumMatch) {
              summary = sumMatch[1]
              inner = inner.slice(1)
            }
          }
          out.push(makeDetails(Boolean(openMatch[1]), summary, transformChildren(inner)))
          i = closeIdx
          continue
        }
      }
    }
    out.push(node)
  }
  return out
}

interface Frame {
  tag: string
  openNode: MdNode
  children: MdNode[]
}

function transformChildren(rawChildren: MdNode[]): MdNode[] {
  const children = transformDetails(rawChildren)
  const out: MdNode[] = []
  const stack: Frame[] = []
  const target = () => (stack.length > 0 ? stack[stack.length - 1]!.children : out)

  for (const node of children) {
    if (node.children) node.children = transformChildren(node.children)
    if (node.type === 'html' && typeof node.value === 'string') {
      const trimmed = node.value.trim()
      if (BR_TAG.test(trimmed)) {
        target().push({ type: 'break' })
        continue
      }
      if (HR_TAG.test(trimmed)) {
        target().push({ type: 'thematicBreak' })
        continue
      }
      const openMatch = PAIRED_OPEN.exec(trimmed)
      if (openMatch) {
        stack.push({ tag: openMatch[1]!.toLowerCase(), openNode: node, children: [] })
        continue
      }
      const closeMatch = PAIRED_CLOSE.exec(trimmed)
      if (closeMatch) {
        const tag = closeMatch[1]!.toLowerCase()
        let hit = -1
        for (let k = stack.length - 1; k >= 0; k--) {
          if (stack[k]!.tag === tag) {
            hit = k
            break
          }
        }
        if (hit !== -1) {
          // Flush any unclosed inner tags back as literal nodes inside the matched tag.
          for (let k = hit + 1; k < stack.length; k++) {
            const unclosed = stack[k]!
            stack[hit]!.children.push(unclosed.openNode, ...unclosed.children)
          }
          const matched = stack[hit]!
          stack.length = hit
          target().push({
            type: 'safeHtml',
            data: { hName: matched.tag },
            children: matched.children,
          })
          continue
        }
      }
    }
    target().push(node)
  }

  // Flush any remaining unclosed tags verbatim so no text is ever lost.
  for (const unclosed of stack) {
    out.push(unclosed.openNode, ...unclosed.children)
  }

  return out
}

/** Cheap check before running `remarkSafeHtml`. */
export const hasHtmlTag = (text: string): boolean => text.includes('<')

/** Remark plugin converting strictly allowlisted, attribute-free HTML tags into safe MDAST nodes. */
export function remarkSafeHtml() {
  return (tree: MdNode) => {
    if (tree.children) tree.children = transformChildren(tree.children)
  }
}
