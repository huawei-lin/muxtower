import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const read = (rel: string) => readFileSync(resolve(process.cwd(), rel), 'utf8')

describe('iOS PWA viewport lock, flex height constraints, and status bar integration', () => {
  it('locks html, body, and #root to 100% height without outer scroll and paints html with bg-bg', () => {
    const css = read('src/styles/tokens.css')
    expect(css).toMatch(/html,\s*body,\s*#root\s*\{[^}]*height:\s*100%;[^}]*overflow:\s*hidden;/s)
    expect(css).toMatch(/html\s*\{[^}]*@apply\s+bg-bg;/s)
  })

  it('matches index.html theme-color to --color-bg in light and dark modes and declares default iOS status bar style', () => {
    const html = read('index.html')
    expect(html).toContain('<meta name="theme-color" media="(prefers-color-scheme: light)" content="#f9fafb" />')
    expect(html).toContain('<meta name="theme-color" media="(prefers-color-scheme: dark)" content="#0d1013" />')
    expect(html).toContain('<meta name="apple-mobile-web-app-status-bar-style" content="default" />')
  })

  it('pins RootLayout to visualViewport CSS variables and keeps min-h-0 on content', () => {
    const root = read('src/routes/__root.tsx')
    expect(root).toContain('useAppViewport()')
    expect(root).toContain('top-[var(--app-top,0px)]')
    expect(root).toContain('h-[var(--app-height,100dvh)]')
    expect(root).toMatch(/ref=\{content\}[^>]*min-h-0/)
  })

  it('keeps min-h-0 on the sessions split container and pads phone drawer panes below the status bar', () => {
    const sessions = read('src/routes/_sessions.tsx')
    expect(sessions).toMatch(/ref=\{splitContainer\}[^>]*min-h-0/)
    expect(sessions).toMatch(/asDrawer\s*\?\s*'[^']*pt-\[env\(safe-area-inset-top\)\][^']*'/)
  })

  it('does not wrap the session Pager in display: contents inside a flex column', () => {
    const session = read('src/routes/_sessions/d.$daemonId.s.$sessionId.tsx')
    expect(session).not.toMatch(/ref=\{views\}[^>]*\bcontents\b/)
    expect(session).toMatch(/ref=\{views\}[^>]*min-h-0/)
  })
})
