// Two base rules of tokens.css, read from the file and matched (`Element.matches`) against what the app's own
// components draw: jsdom lays nothing out and applies no cascade layers, so the rule's selector is what is
// checked here; the pixels it gives are the browser's.
import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Sidebar } from '@/routes/-sidebar'
import { wrapper } from '@/test/render'

vi.mock('@/features/sessions/hooks/use-session-entries', () => ({
  useSessionEntries: () => ({ entries: [], daemons: [], loading: false }),
}))

const css = readFileSync(resolve(process.cwd(), 'src/styles/tokens.css'), 'utf8')

/** The selector list of the rule whose whole body is `declaration`. */
function selectorOf(declaration: string): string {
  const rules = [...css.matchAll(/([^{}]*)\{\s*([^{}]*?)\s*\}/g)].filter((m) => m[2] === declaration)
  expect(rules).toHaveLength(1)
  return rules[0]![1]!.replace(/\/\*[\s\S]*?\*\//g, '').trim()
}

function Menu() {
  return (
    <DropdownMenu open>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" aria-label="More actions" />
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuItem>Rename</DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem>Archive</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

describe('what can be pressed shows the pointer', () => {
  const pointer = selectorOf('cursor: pointer;')

  it('every enabled button, whichever component drew it: Button, its plain variant, a role="button", a <summary>, a menu trigger', () => {
    render(
      <>
        <Button>Send</Button>
        <Button variant="plain">A row</Button>
        <Button variant="link" size="xs">
          Retry
        </Button>
        <div role="button" tabIndex={0}>
          A card
        </div>
        <details>
          <summary>Details</summary>
        </details>
        <Menu />
      </>,
    )
    for (const name of ['Send', 'A row', 'Retry', 'A card', 'More actions'])
      expect(screen.getByRole('button', { name }).matches(pointer), name).toBe(true)
    expect(screen.getByText('Details').matches(pointer)).toBe(true)
  })

  it('not a disabled one, and not a menu item: menus keep the arrow, as native ones do', () => {
    render(
      <>
        <Button disabled>Send</Button>
        <div role="button" aria-disabled="true">
          A card
        </div>
        <Menu />
      </>,
    )
    expect(screen.getByRole('button', { name: 'Send' }).matches(pointer)).toBe(false)
    expect(screen.getByRole('button', { name: 'A card' }).matches(pointer)).toBe(false)
    for (const item of screen.getAllByRole('menuitem')) {
      expect(item.matches(pointer)).toBe(false)
      expect(item.className).toMatch(/\bcursor-default\b/)
    }
  })

  it('no Button look sets a cursor of its own: a utility would win over the base rule', () => {
    const variants = ['primary', 'secondary', 'outline', 'danger', 'ghost', 'approve', 'option', 'link', 'plain'] as const
    render(
      <>
        {variants.map((v) => (
          <Button key={v} variant={v}>
            {v}
          </Button>
        ))}
      </>,
    )
    for (const v of variants) expect(screen.getByRole('button', { name: v }).className, v).not.toMatch(/\bcursor-/)
  })
})

describe('what a scrolling column holds keeps its height: the column scrolls instead', () => {
  const keeps = selectorOf('flex-shrink: 0;')

  it('the rows of a column that scrolls: the real sidebar, its Inbox row among them (0.1.252: it was squashed)', async () => {
    const root = createRootRoute({ component: () => <Sidebar /> })
    const router = createRouter({ routeTree: root, history: createMemoryHistory() })
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <RouterProvider router={router} />
      </Wrapper>,
    )
    const inbox = await screen.findByRole('link', { name: 'Inbox' })
    expect(inbox.matches(keeps)).toBe(true)
    // What it is kept from: the sidebar's own column, which scrolls.
    expect(inbox.parentElement!.className).toMatch(/\bflex-col\b.*\boverflow-y-auto\b/)
  })

  it('a nested scroller and a textarea in such a column may still yield to what is around them', () => {
    render(
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto">
        <div className="overflow-y-auto">a nested scroller</div>
        <textarea aria-label="Draft" />
      </div>,
    )
    expect(screen.getByText('a nested scroller').matches(keeps)).toBe(false)
    expect(screen.getByRole('textbox', { name: 'Draft' }).matches(keeps)).toBe(false)
  })

  it('a menu that scrolls: its items and its separator', () => {
    render(<Menu />)
    expect(screen.getByRole('menu').className).toMatch(/\bflex-col\b.*\boverflow-y-auto\b/)
    expect(screen.getByRole('separator').matches(keeps)).toBe(true)
    for (const item of screen.getAllByRole('menuitem')) expect(item.matches(keeps)).toBe(true)
  })

  it('not the rows of a column that does not scroll', () => {
    render(
      <div className="flex flex-col">
        <a href="/inbox">Inbox</a>
      </div>,
    )
    expect(screen.getByRole('link', { name: 'Inbox' }).matches(keeps)).toBe(false)
  })
})
