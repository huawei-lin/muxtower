import type { ComponentProps, ReactElement } from 'react'
import ReactMarkdown, { defaultUrlTransform, type Components } from 'react-markdown'
import remarkCjkFriendly from 'remark-cjk-friendly'
import remarkGfm from 'remark-gfm'
import { cn } from '@/lib/cn'
import { CodeBlock } from './code-block'
import { remarkCjkAutolink } from './markdown-autolink'
import { remarkFormulas } from './markdown-math'
import { MathFormula } from './math-formula'
import { isLocalLinkHref, MarkdownLink, slugifyHeading } from './markdown-link'

export { MarkdownLinkContext, type MarkdownLinkHandler, type MarkdownLinkTarget } from './markdown-link'

type Tag = 'h3' | 'h4' | 'h5' | 'p' | 'ul' | 'ol' | 'li' | 'blockquote' | 'th' | 'td'

interface HastNode {
  type?: string
  value?: string
  children?: HastNode[]
  position?: { start?: { line?: number }; end?: { line?: number } }
}

function nodeText(node: HastNode | undefined): string {
  if (!node) return ''
  if (typeof node.value === 'string') return node.value
  return node.children ? node.children.map(nodeText).join('') : ''
}

function lineAttrs(node: HastNode | undefined) {
  const start = node?.position?.start?.line
  const end = node?.position?.end?.line
  if (!start) return undefined
  return {
    'data-line': start,
    'data-line-end': end && end >= start ? end : start,
  }
}

/** An element with our classes; react-markdown's `node` prop stays off the DOM. */
const styled = (Tag: Tag, className: string, options?: { lines?: boolean; heading?: boolean }) =>
  function Styled({ node, ...props }: ComponentProps<Tag> & { node?: HastNode }) {
    const lines = options?.lines ? lineAttrs(node) : undefined
    const heading = options?.heading ? slugifyHeading(nodeText(node)) : undefined
    return <Tag className={className} {...(props as object)} {...lines} data-heading={heading || undefined} />
  }

const components: Components = {
  h1: styled('h3', 'mt-1 text-base font-semibold', { lines: true, heading: true }),
  h2: styled('h3', 'mt-1 text-base font-semibold', { lines: true, heading: true }),
  h3: styled('h4', 'mt-1 font-semibold', { lines: true, heading: true }),
  h4: styled('h5', 'font-semibold', { lines: true, heading: true }),
  h5: styled('h5', 'font-semibold', { lines: true, heading: true }),
  h6: styled('h5', 'font-semibold', { lines: true, heading: true }),
  p: styled('p', 'leading-relaxed', { lines: true }),
  ul: styled('ul', 'list-disc space-y-0.5 pl-5'),
  ol: styled('ol', 'list-decimal space-y-0.5 pl-5'),
  li: styled('li', 'pl-0.5 [&>input]:mr-1.5', { lines: true }),
  blockquote: styled('blockquote', 'border-l-2 border-border pl-3 text-fg-muted', { lines: true }),
  pre: ({ node, ...props }) => (
    <CodeBlock
      {...props}
      {...lineAttrs(node as HastNode | undefined)}
      className="overflow-x-auto rounded-md bg-surface-muted p-2.5 font-mono text-xs leading-snug [&_code]:bg-transparent [&_code]:p-0"
    />
  ),
  th: styled('th', 'border border-border bg-surface-muted px-2 py-1 text-left font-medium'),
  td: styled('td', 'border border-border px-2 py-1 align-top'),
  a: MarkdownLink,
  code: ({ node: _node, className, children }) => (
    <code className={cn('rounded bg-surface-muted px-1 py-0.5 font-mono', className)}>{children}</code>
  ),
  span: ({ node, ...props }) => {
    const source = node?.properties.dataFormula
    if (typeof source !== 'string') return <span {...props} />
    const display = source.startsWith('$$') || source.startsWith('\\[')
    const width = source.startsWith('$') && !display ? 1 : 2
    return <MathFormula source={source} tex={source.slice(width, -width)} display={display} />
  },
  hr: ({ node }) => <hr {...lineAttrs(node as HastNode | undefined)} className="border-border" />,
  table: ({ node, children }) => (
    <div {...lineAttrs(node as HastNode | undefined)} className="overflow-x-auto">
      <table className="min-w-full border-collapse text-xs">{children}</table>
    </div>
  ),
}

/** Keeps local file link URLs (`file:///`, `file://localhost/`, `vscode://file/`, `doc.md:5-42`) so
 *  `MarkdownLink` can open daemon-served local files, while preserving `react-markdown`'s default URL
 *  sanitization (`javascript:`, `vbscript:`, `data:` stay blocked). */
function urlTransform(url: string, key: string): string {
  const trimmed = url.trim()
  if (key === 'href' && isLocalLinkHref(trimmed)) return trimmed
  return defaultUrlTransform(url)
}

/** Agents' replies are Markdown (GitHub flavour: tables, task lists, strikethrough). Raw HTML in them
 *  is shown as text, never rendered. Wide tables and code scroll on their own, never the page; code blocks
 *  have a Copy button. */
export function Markdown({ children, className }: { children: string; className?: ComponentProps<'div'>['className'] }) {
  return (
    <div
      className={cn(
        'flex min-w-0 flex-col gap-2 break-words [&_[data-preview-highlight=true]]:rounded-sm [&_[data-preview-highlight=true]]:bg-accent/15',
        className,
      )}
    >
      {parsed(children)}
    </div>
  )
}

const PLUGINS = [remarkGfm, remarkCjkAutolink, remarkCjkFriendly]
/** How many texts keep what they were parsed into: a long conversation's replies (400 items at most),
 *  with room for a few others. */
const KEEP = 600
const kept = new Map<string, ReactElement>()

/** A text's elements, parsed once (`ReactMarkdown` is a plain function of its text: the same text gives
 *  the same elements, which can be drawn again anywhere): a conversation opened again, or a reply scrolled
 *  back into view in a long one, is not parsed again. The latest `KEEP` texts are kept. */
function parsed(text: string): ReactElement {
  let elements = kept.get(text)
  if (elements) kept.delete(text)
  else {
    const math = text.includes('$') || text.includes('\\(') || text.includes('\\[')
    elements = ReactMarkdown({
      children: text,
      remarkPlugins: math ? [...PLUGINS, [remarkFormulas, text]] : PLUGINS,
      urlTransform,
      components,
    })
  }
  kept.set(text, elements)
  if (kept.size > KEEP) kept.delete(kept.keys().next().value!)
  return elements
}
