import { createContext, useContext, type ComponentProps } from 'react'
import { cn } from '@/lib/cn'
import { useExternalLinkProps } from '@/lib/external-links'
import { focusRing } from './styles'

/** Parsed local file or intra-document link target (`file:///...#L5-L42`, `doc.md:5-42`, `#3.2`, etc.). */
export interface MarkdownLinkTarget {
  href: string
  /** Normalized local path (`/...`, `~/...`, or relative), or `""` for a pure `#anchor`/`#L5` jump. */
  path: string
  /** Optional 1-based start line from `#L5`, `#L5-L42`, `:5`, `:5-42`, `:5:1`, etc. */
  line?: number
  /** Optional 1-based end line from `#L5-L42` or `:5-42`. */
  endLine?: number
  /** Non-line fragment anchor (e.g. `32-section` or `motivation`). */
  anchor?: string
}

/** Handles a local file link (`[notes.md](file:///...)`, `[L5-L42](doc.md:5-42)`, or `#section`) inside a conversation or preview. */
export type MarkdownLinkHandler = (target: MarkdownLinkTarget) => void

/** Optional override for local file links in Markdown, read dynamically so `Markdown` still caches parsed elements. */
export const MarkdownLinkContext = createContext<MarkdownLinkHandler | null>(null)

const SCHEME = /^[a-zA-Z][a-zA-Z0-9+.-]*:/
const FILE_LOCALHOST = /^file:\/\/localhost(\/.*)$/i
const EDITOR_FILE_SCHEME = /^(?:vscode|cursor|windsurf):\/\/file(\/.*)$/i
const FRAGMENT_LINE_RANGE = /^L?(\d+)(?:C\d+)?(?:-L?(\d+)(?:C\d+)?)?$/i
const PATH_LINE_SUFFIX = /^(.*?\S):(\d+)(?::\d+)?(?:-(\d+)(?::\d+)?)?$/

function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value)
  } catch {
    return value
  }
}

/** GitHub-compatible Unicode heading slug (`3.2 离线 Patch-Delta` → `32-离线-patch-delta`) for `#anchor` jumps. */
export function slugifyHeading(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s-]/gu, '')
    .replace(/\s+/g, '-')
    .replace(/-+/g, '-')
    .replace(/^-|-$/g, '')
}

/** Resolves a relative link path (`./other.md`, `../spec.md`) against the currently open file's directory. */
export function resolveRelativePath(currentFilePath: string, targetPath: string): string {
  if (!targetPath || targetPath.startsWith('/') || targetPath.startsWith('~/')) return targetPath
  const slash = currentFilePath.lastIndexOf('/')
  const dir = slash >= 0 ? currentFilePath.slice(0, slash) : ''
  const isAbs = currentFilePath.startsWith('/')
  const parts = (dir ? dir.split('/') : []).concat(targetPath.split('/'))
  const out: string[] = []
  for (const part of parts) {
    if (!part || part === '.') continue
    if (part === '..') {
      if (out.length > 0 && out[out.length - 1] !== '..') out.pop()
      else if (!isAbs) out.push('..')
    } else {
      out.push(part)
    }
  }
  return (isAbs ? '/' : '') + out.join('/')
}

/** Parses a `#...` fragment into either a 1-based line range (`#L5-L42`, `#L5`, `#5-42`) or a heading anchor. */
export function parseLinkFragment(fragment: string): { line?: number; endLine?: number; anchor?: string } {
  const clean = fragment.startsWith('#') ? fragment.slice(1) : fragment
  const decoded = safeDecode(clean).trim()
  if (!decoded) return {}
  const match = FRAGMENT_LINE_RANGE.exec(decoded)
  if (match) {
    const line = Number(match[1])
    const endLine = match[2] ? Number(match[2]) : undefined
    if (line > 0) return endLine && endLine >= line ? { line, endLine } : { line }
  }
  return { anchor: decoded }
}

function splitPathLineSuffix(rawPath: string): { path: string; line?: number; endLine?: number } {
  const match = PATH_LINE_SUFFIX.exec(rawPath)
  if (!match) return { path: rawPath }
  const base = match[1]!
  // Guard against genuine URI schemes with numeric bodies like `tel:12345` or `urn:123`: require a path
  // separator or extension dot before the `:line` suffix (e.g. `plan.md:5-42`, `/srv/README:10`).
  if (!base.includes('/') && !base.includes('.') && !base.startsWith('~')) return { path: rawPath }
  const line = Number(match[2])
  const endLine = match[3] ? Number(match[3]) : undefined
  if (line <= 0) return { path: rawPath }
  return endLine && endLine >= line ? { path: base, line, endLine } : { path: base, line }
}

/** Parses a Markdown link `href` to a local file target (`path`, optional `line`/`endLine`/`anchor`), or null for
 *  web, protocol-relative, pure `#anchor`, or non-file URI schemes. */
export function parseLocalLink(href: string): MarkdownLinkTarget | null {
  const trimmed = href.trim()
  if (!trimmed || trimmed.startsWith('#') || trimmed.startsWith('//')) return null

  const hashIndex = trimmed.indexOf('#')
  const beforeHash = hashIndex === -1 ? trimmed : trimmed.slice(0, hashIndex)
  const fragment = hashIndex === -1 ? '' : trimmed.slice(hashIndex + 1)
  const queryIndex = beforeHash.indexOf('?')
  const rawBase = queryIndex === -1 ? beforeHash : beforeHash.slice(0, queryIndex)

  let pathCandidate: string | null = null
  const lower = rawBase.toLowerCase()
  if (lower.startsWith('file:///')) {
    pathCandidate = safeDecode(rawBase.slice(7))
  } else {
    const localhostMatch = FILE_LOCALHOST.exec(rawBase)
    const editorMatch = localhostMatch ? null : EDITOR_FILE_SCHEME.exec(rawBase)
    if (localhostMatch) {
      pathCandidate = safeDecode(localhostMatch[1]!)
    } else if (editorMatch) {
      pathCandidate = safeDecode(editorMatch[1]!)
    } else if (!rawBase.includes('://')) {
      const decoded = safeDecode(rawBase).trim()
      const split = splitPathLineSuffix(decoded)
      if (!SCHEME.test(split.path)) {
        if (!split.path || split.path.includes('\0')) return null
        const frag = parseLinkFragment(fragment)
        return {
          href: trimmed,
          path: split.path,
          line: frag.line ?? split.line,
          endLine: frag.line !== undefined ? frag.endLine : split.endLine,
          anchor: frag.anchor,
        }
      }
      return null
    } else {
      return null
    }
  }

  if (!pathCandidate || !pathCandidate.startsWith('/') || pathCandidate.includes('\0')) return null
  const split = splitPathLineSuffix(pathCandidate)
  if (!split.path.startsWith('/')) return null
  const frag = parseLinkFragment(fragment)
  return {
    href: trimmed,
    path: split.path,
    line: frag.line ?? split.line,
    endLine: frag.line !== undefined ? frag.endLine : split.endLine,
    anchor: frag.anchor,
  }
}

/** Normalizes a Markdown link `href` to a local path (`/...`, `~/...`, or relative), or null for web, anchor,
 *  protocol-relative, or other URI schemes. */
export function localLinkPath(href: string): string | null {
  return parseLocalLink(href)?.path ?? null
}

/** Whether `href` is a safe local file reference that `urlTransform` should preserve (including `file:///`,
 *  `file://localhost/`, editor `vscode://file/` links, and `file.md:5-42` line suffixes). */
export function isLocalLinkHref(href: string): boolean {
  return parseLocalLink(href) !== null
}

/** Markdown `<a>` element: opens local file links (and unmatched `#anchor`/`#L5` jumps) through
 *  `MarkdownLinkContext`, falls back to quiet text for local links with no handler (never a broken `file:///`
 *  or 404 link), and keeps normal external/footnote anchor links unchanged. */
export function MarkdownLink({ node: _node, href, className, children, ...props }: ComponentProps<'a'> & { node?: unknown }) {
  const onOpenFile = useContext(MarkdownLinkContext)
  const raw = typeof href === 'string' ? href : ''
  const local = raw ? parseLocalLink(raw) : null
  const internal = raw.startsWith('#')
  const external = useExternalLinkProps(local === null && !internal ? raw : undefined, internal ? undefined : '_blank')

  if (local !== null) {
    const label = local.line ? `${local.path}:${local.line}${local.endLine ? `-${local.endLine}` : ''}` : local.path
    if (onOpenFile) {
      return (
        <button
          type="button"
          title={label}
          onClick={() => onOpenFile(local)}
          className={cn('inline cursor-pointer text-left text-accent underline underline-offset-2', focusRing, className)}
        >
          {children}
        </button>
      )
    }
    return (
      <span title={label} className={cn('text-fg-muted', className)}>
        {children}
      </span>
    )
  }

  return (
    <a
      {...props}
      href={internal ? href : (external.href ?? href)}
      target={internal ? undefined : external.target}
      rel={internal ? undefined : 'noreferrer noopener'}
      onClick={(e) => {
        props.onClick?.(e)
        if (e.defaultPrevented || !internal || !onOpenFile) return
        const id = safeDecode(raw.slice(1))
        if (id && document.getElementById(id)) return
        e.preventDefault()
        onOpenFile({ href: raw, path: '', ...parseLinkFragment(raw) })
      }}
      className={cn('text-accent underline underline-offset-2', className)}
    >
      {children}
    </a>
  )
}
