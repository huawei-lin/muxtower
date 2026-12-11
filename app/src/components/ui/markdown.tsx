import type { ComponentProps, ReactElement } from 'react'
import ReactMarkdown, { defaultUrlTransform, type Components } from 'react-markdown'
import remarkCjkFriendly from 'remark-cjk-friendly'
import remarkGfm from 'remark-gfm'
import { cn } from '@/lib/cn'
import { CodeBlock } from './code-block'
import { MarkdownLink } from './markdown-link'

export { MarkdownLinkContext, type MarkdownLinkHandler } from './markdown-link'

type Tag = 'h3' | 'h4' | 'h5' | 'p' | 'ul' | 'ol' | 'li' | 'blockquote' | 'th' | 'td'

/** An element with our classes; react-markdown's `node` prop stays off the DOM. */
const styled = (Tag: Tag, className: string) =>
  function Styled({ node: _node, ...props }: ComponentProps<Tag> & { node?: unknown }) {
    return <Tag className={className} {...(props as object)} />
  }

const components: Components = {
  h1: styled('h3', 'mt-1 text-base font-semibold'),
  h2: styled('h3', 'mt-1 text-base font-semibold'),
  h3: styled('h4', 'mt-1 font-semibold'),
  h4: styled('h5', 'font-semibold'),
  h5: styled('h5', 'font-semibold'),
  h6: styled('h5', 'font-semibold'),
  p: styled('p', 'leading-relaxed'),
  ul: styled('ul', 'list-disc space-y-0.5 pl-5'),
  ol: styled('ol', 'list-decimal space-y-0.5 pl-5'),
  li: styled('li', 'pl-0.5 [&>input]:mr-1.5'),
  blockquote: styled('blockquote', 'border-l-2 border-border pl-3 text-fg-muted'),
  pre: (props) => (
    <CodeBlock
      {...props}
      className="overflow-x-auto rounded-md bg-surface-muted p-2.5 font-mono text-xs leading-snug [&_code]:bg-transparent [&_code]:p-0"
    />
  ),
  th: styled('th', 'border border-border bg-surface-muted px-2 py-1 text-left font-medium'),
  td: styled('td', 'border border-border px-2 py-1 align-top'),
  a: MarkdownLink,
  code: ({ node: _node, className, children }) => (
    <code className={cn('rounded bg-surface-muted px-1 py-0.5 font-mono', className)}>{children}</code>
  ),
  hr: () => <hr className="border-border" />,
  table: ({ node: _node, children }) => (
    <div className="overflow-x-auto">
      <table className="min-w-full border-collapse text-xs">{children}</table>
    </div>
  ),
}

/** Keeps `file:///` link URLs so `MarkdownLink` can open daemon-served local files, while preserving
 *  `react-markdown`'s default URL sanitization (`javascript:`, `vbscript:`, `data:` stay blocked). */
function urlTransform(url: string, key: string): string {
  if (key === 'href' && url.trim().slice(0, 8).toLowerCase() === 'file:///') return url.trim()
  return defaultUrlTransform(url)
}

/** Agents' replies are Markdown (GitHub flavour: tables, task lists, strikethrough). Raw HTML in them
 *  is shown as text, never rendered. Wide tables and code scroll on their own, never the page; code blocks
 *  have a Copy button. */
export function Markdown({ children, className }: { children: string; className?: ComponentProps<'div'>['className'] }) {
  return <div className={cn('flex min-w-0 flex-col gap-2 break-words', className)}>{parsed(children)}</div>
}

const PLUGINS = [remarkGfm, remarkCjkFriendly]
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
  else elements = ReactMarkdown({ children: text, remarkPlugins: PLUGINS, urlTransform, components })
  kept.set(text, elements)
  if (kept.size > KEEP) kept.delete(kept.keys().next().value!)
  return elements
}
