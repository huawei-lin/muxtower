import 'katex/dist/katex.min.css'
import type { ComponentProps, ReactElement } from 'react'
import ReactMarkdown, { defaultUrlTransform, type Components, type Options } from 'react-markdown'
import rehypeHighlight from 'rehype-highlight'
import rehypeKatex from 'rehype-katex'
import remarkCjkFriendly from 'remark-cjk-friendly'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import { cn } from '@/lib/cn'
import { CodeBlock } from './code-block'
import { remarkCjkAutolink } from './markdown-autolink'
import { hasHtmlTag, remarkSafeHtml } from './markdown-html'
import { MarkdownImg } from './markdown-image'
import { isLocalLinkHref, MarkdownLink, slugifyHeading } from './markdown-link'
import { hasCodeFence, hasMathSyntax, normalizeMath } from './markdown-math'

export { MarkdownLinkContext, type MarkdownLinkHandler, type MarkdownLinkTarget } from './markdown-link'

export { MarkdownImageContext, type MarkdownImageRenderer } from './markdown-image'

type Tag = 'h3' | 'h4' | 'h5' | 'p' | 'ul' | 'ol' | 'li' | 'blockquote' | 'th' | 'td' | 'kbd' | 'mark' | 'del' | 'u' | 'details' | 'summary'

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

/** An element with our classes merged with any remark/rehype class (e.g. GFM task lists); `node` stays off the DOM. */
const styled = (Tag: Tag, className: string, options?: { lines?: boolean; heading?: boolean }) =>
  function Styled({ node, className: extra, ...props }: ComponentProps<Tag> & { node?: HastNode }) {
    const lines = options?.lines ? lineAttrs(node) : undefined
    const heading = options?.heading ? slugifyHeading(nodeText(node)) : undefined
    return <Tag {...(props as object)} {...lines} data-heading={heading || undefined} className={cn(className, extra)} />
  }

const components: Components = {
  h1: styled('h3', 'mt-1 text-base font-semibold', { lines: true, heading: true }),
  h2: styled('h3', 'mt-1 text-base font-semibold', { lines: true, heading: true }),
  h3: styled('h4', 'mt-1 font-semibold', { lines: true, heading: true }),
  h4: styled('h5', 'font-semibold', { lines: true, heading: true }),
  h5: styled('h5', 'font-semibold', { lines: true, heading: true }),
  h6: styled('h5', 'font-semibold', { lines: true, heading: true }),
  p: styled('p', 'leading-relaxed', { lines: true }),
  ul: styled('ul', 'list-disc space-y-0.5 pl-5 [&.contains-task-list]:list-none [&.contains-task-list]:pl-1'),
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
  td: styled('td', 'border border-border px-2 py-1 align-top leading-relaxed'),
  kbd: styled('kbd', 'rounded border border-border bg-surface-muted px-1 py-0.5 font-mono text-xs'),
  mark: styled('mark', 'rounded bg-state-permission-soft px-0.5 text-fg'),
  del: styled('del', 'text-fg-muted line-through'),
  u: styled('u', 'underline underline-offset-2'),
  details: styled('details', 'rounded-md border border-border bg-surface-muted px-2.5 py-1.5 [&>:not(summary)]:mt-2'),
  summary: styled('summary', 'font-medium text-fg select-none'),
  a: MarkdownLink,
  img: MarkdownImg,
  code: ({ node: _node, className, children }) => (
    <code className={cn('rounded bg-surface-muted px-1 py-0.5 font-mono', className)}>{children}</code>
  ),
  hr: ({ node }) => <hr {...lineAttrs(node as HastNode | undefined)} className="border-border" />,
  table: ({ node, children }) => (
    <div {...lineAttrs(node as HastNode | undefined)} className="overflow-x-auto">
      <table className="min-w-full border-collapse text-xs">{children}</table>
    </div>
  ),
}

/** Keeps local file image (`file:///`) and link (`file:///`, `file://localhost/`, `vscode://file/`,
 *  `doc.md:5-42`) URLs so `MarkdownImg` and `MarkdownLink` can resolve daemon-served local files, while
 *  preserving `react-markdown`'s default URL sanitization (`javascript:`, `vbscript:`, `data:` stay blocked). */
function urlTransform(url: string, key: string): string {
  const trimmed = url.trim()
  if (key === 'src' && trimmed.slice(0, 8).toLowerCase() === 'file:///') return trimmed
  if (key === 'href' && isLocalLinkHref(trimmed)) return trimmed
  return defaultUrlTransform(url)
}

/** Agents' replies are Markdown (GitHub flavour: tables, task lists, strikethrough, footnotes; KaTeX math;
 *  highlighted code blocks; lazy Mermaid diagrams; inline images; safe inline HTML like `<br>`/`<sub>`/`<kbd>`
 *  and `<details>`). Unsafe or unknown raw HTML is shown as text, never rendered. Wide tables, equations and
 *  code scroll on their own, never the page; code blocks have a Copy button. */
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

const BASE_REMARK: NonNullable<Options['remarkPlugins']> = [remarkGfm, remarkCjkAutolink, remarkCjkFriendly]
const HTML_REMARK: NonNullable<Options['remarkPlugins']> = [remarkGfm, remarkCjkAutolink, remarkCjkFriendly, remarkSafeHtml]
const MATH_REMARK: NonNullable<Options['remarkPlugins']> = [
  remarkGfm,
  remarkCjkAutolink,
  remarkCjkFriendly,
  [remarkMath, { singleDollarTextMath: false }],
]
const MATH_HTML_REMARK: NonNullable<Options['remarkPlugins']> = [
  remarkGfm,
  remarkCjkAutolink,
  remarkCjkFriendly,
  [remarkMath, { singleDollarTextMath: false }],
  remarkSafeHtml,
]
const KATEX_PLUGIN: NonNullable<Options['rehypePlugins']>[number] = [rehypeKatex, { throwOnError: false, strict: false, trust: false }]
const HIGHLIGHT_PLUGIN: NonNullable<Options['rehypePlugins']>[number] = [
  rehypeHighlight,
  { detect: false, ignoreMissing: true, plainText: ['mermaid'] },
]
const REHYPE_NONE: NonNullable<Options['rehypePlugins']> = []
const REHYPE_MATH: NonNullable<Options['rehypePlugins']> = [KATEX_PLUGIN]
const REHYPE_CODE: NonNullable<Options['rehypePlugins']> = [HIGHLIGHT_PLUGIN]
const REHYPE_BOTH: NonNullable<Options['rehypePlugins']> = [KATEX_PLUGIN, HIGHLIGHT_PLUGIN]

/** How many texts keep what they were parsed into: a long conversation's replies (400 items at most),
 *  with room for a few others. */
const KEEP = 600
const kept = new Map<string, ReactElement>()

/** A text's elements, parsed once (`ReactMarkdown` is a plain function of its text: the same text gives
 *  the same elements, which can be drawn again anywhere): a conversation opened again, or a reply scrolled
 *  back into view in a long one, is not parsed again. Math, safe HTML, and syntax highlighting only run when
 *  the text actually contains them, keeping plain-text replies at zero extra cost. */
function parsed(text: string): ReactElement {
  let elements = kept.get(text)
  if (elements) kept.delete(text)
  else {
    const math = hasMathSyntax(text)
    const html = hasHtmlTag(text)
    const code = hasCodeFence(text)
    const source = math ? normalizeMath(text) : text
    const remarkPlugins = math && html ? MATH_HTML_REMARK : math ? MATH_REMARK : html ? HTML_REMARK : BASE_REMARK
    const rehypePlugins = math && code ? REHYPE_BOTH : math ? REHYPE_MATH : code ? REHYPE_CODE : REHYPE_NONE
    elements = ReactMarkdown({
      children: source,
      remarkPlugins,
      rehypePlugins,
      urlTransform,
      components,
    })
  }
  kept.set(text, elements)
  if (kept.size > KEEP) kept.delete(kept.keys().next().value!)
  return elements
}
