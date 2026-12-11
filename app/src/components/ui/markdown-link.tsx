import { createContext, useContext, type ComponentProps } from 'react'
import { cn } from '@/lib/cn'
import { focusRing } from './styles'

/** Handles a local file link (`[notes.md](file:///...)` or `[notes.md](docs/notes.md)`) inside a conversation. */
export type MarkdownLinkHandler = (target: { href: string; path: string }) => void

/** Optional override for local file links in Markdown, read dynamically so `Markdown` still caches parsed elements. */
export const MarkdownLinkContext = createContext<MarkdownLinkHandler | null>(null)

const SCHEME = /^[a-zA-Z][a-zA-Z0-9+.-]*:/

function stripQueryFragment(target: string): string {
  const hash = target.indexOf('#')
  const withoutHash = hash === -1 ? target : target.slice(0, hash)
  const query = withoutHash.indexOf('?')
  return query === -1 ? withoutHash : withoutHash.slice(0, query)
}

function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value)
  } catch {
    return value
  }
}

/** Normalizes a Markdown link `href` to a local path (`/...`, `~/...`, or relative), or null for web, anchor,
 *  protocol-relative, or other URI schemes. */
export function localLinkPath(href: string): string | null {
  const trimmed = href.trim()
  if (!trimmed || trimmed.startsWith('#') || trimmed.startsWith('//')) return null
  if (trimmed.slice(0, 8).toLowerCase() === 'file:///') {
    const path = safeDecode(stripQueryFragment(trimmed.slice(7)))
    return path.startsWith('/') && !path.includes('\0') ? path : null
  }
  if (SCHEME.test(trimmed)) return null
  const path = safeDecode(stripQueryFragment(trimmed)).trim()
  return path && !path.includes('\0') ? path : null
}

/** Markdown `<a>` element: opens local file links through `MarkdownLinkContext` when inside a conversation,
 *  falls back to quiet text for local links with no handler (never a broken `file:///` or 404 link), and keeps
 *  normal external/anchor links unchanged. */
export function MarkdownLink({ node: _node, href, className, children, ...props }: ComponentProps<'a'> & { node?: unknown }) {
  const onOpenFile = useContext(MarkdownLinkContext)
  const raw = typeof href === 'string' ? href : ''
  const local = raw ? localLinkPath(raw) : null

  if (local !== null) {
    if (onOpenFile) {
      return (
        <button
          type="button"
          title={local}
          onClick={() => onOpenFile({ href: raw, path: local })}
          className={cn('inline cursor-pointer text-left text-accent underline underline-offset-2', focusRing, className)}
        >
          {children}
        </button>
      )
    }
    return (
      <span title={local} className={cn('text-fg-muted', className)}>
        {children}
      </span>
    )
  }

  const internal = raw.startsWith('#')
  return (
    <a
      {...props}
      href={href}
      target={internal ? undefined : '_blank'}
      rel={internal ? undefined : 'noreferrer noopener'}
      className={cn('text-accent underline underline-offset-2', className)}
    >
      {children}
    </a>
  )
}
