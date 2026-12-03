export function shortenHome(path: string, home: string | null | undefined): string {
  if (!path || !home) return path
  const root = home.replace(/\/+$/, '')
  if (path === home || path === root) return '~'
  return path.startsWith(root + '/') ? '~' + path.slice(root.length) : path
}

export function expandHome(path: string, home: string | null | undefined): string {
  if (!home) return path
  if (path === '~') return home
  return path.startsWith('~/') ? home.replace(/\/+$/, '') + path.slice(1) : path
}

/** Folder label, including the conventional home prefixes used when listing paths from older sources. */
export function folderLabelForPath(path: string | null | undefined, home?: string | null): string | null {
  if (!path) return null
  const cwd = path.replace(/\/+$/, '') || '/'
  const shortened = shortenHome(cwd, home)
  if (shortened !== cwd) return shortened
  return shortenHome(cwd, cwd.match(/^\/(?:home|Users)\/[^/]+(?=\/|$)|^\/root(?=\/|$)/)?.[0])
}
