import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { HOLD_MS } from '@/components/ui/press'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { SessionRow } from './session-row'
import rowSource from './session-row.tsx?raw'

const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon
const base = {
  id: 's1',
  name: 'Upload worker',
  runtime: 'some-agent',
  cwd: '/home/me/projects/photo-album',
  source: 'launched',
  machine: 'build-box',
  state: 'needs_permission',
  needs_attention: true,
  pending: { tool_name: 'Bash', detail: 'npm test' },
  notify: 'needs',
  auto_read: true,
  team_role: 'worker — uploads: keeps the queue moving',
  capabilities: {},
  updated_at: '2026-10-25T10:00:00Z',
} as unknown as Session

async function renderRow(session: Session = base) {
  const root = createRootRoute({ component: () => <SessionRow entry={{ key: `${daemon.id}/s1`, daemon, session }} /> })
  const page = createRoute({ getParentRoute: () => root, path: 'd/$daemonId/s/$sessionId' })
  const router = createRouter({ routeTree: root.addChildren([page]), history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await screen.findByRole('link')
  return router
}

const near = {
  tokens: 344_000,
  threshold: 400_000,
  threshold_source: 'model_default',
  window: 1_000_000,
  model: 'm',
  read_at: '2026-10-25T10:00:00Z',
  stale: false,
}

const line = (name: string) => document.querySelector<HTMLElement>(`[data-row-line="${name}"]`)!

describe('SessionRow', () => {
  it('line 1: the name, its marks, the device, the source last; line 2: the role as stored and the folder; line 3: what it asks and when', async () => {
    await renderRow()
    const name = line('name')
    expect(name.children[0]).toHaveTextContent(/^Upload worker$/)
    expect(name.querySelector('[data-row-name]')).toHaveTextContent(/^Upload worker$/) // the speed spec reads it
    // The marks stand over the line's end (an unseen closed copy keeps their room in it).
    const strip = name.querySelector('[data-mark-strip]')!
    expect(name.querySelector('[data-mark-spacer]')).toHaveAttribute('aria-hidden', 'true')
    const first = [...strip.children].map((el) => el.getAttribute('aria-label') ?? el.textContent)
    expect(first).toEqual(['Notifications: Only when it needs me', 'Mark read automatically', 'build-box', 'Started by muxtower'])
    const second = line('place')
    expect(second.children[0]).toHaveTextContent(/^worker — uploads: keeps the queue moving$/) // whole, unparsed
    expect(second.children[1]).toHaveTextContent('photo-album')
    const third = line('said')
    expect(third.children[0]).toHaveTextContent('Bash: npm test')
    expect(third.children[1]?.tagName).toBe('TIME')
    // The state is on the avatar's corner, named.
    expect(screen.getByRole('img', { name: 'Needs approval' })).toBeInTheDocument()
  })

  it('the keyboard’s card lists one item a line, icon and words, the machine among them', async () => {
    await renderRow()
    const items = [...line('name').querySelectorAll('[data-mark-card] [data-mark-item]')]
    expect(items.map((item) => item.textContent)).toEqual([
      'Notifications: Only when it needs me',
      'Mark read automatically',
      'Machine: build-box',
      'Started by muxtower',
    ])
    for (const item of items) expect(item.querySelector('svg')).not.toBeNull() // an icon, then its words
    expect(line('name').querySelector('[data-mark-card]')!.className).toContain('flex-col') // one a line
  })

  it('says "No role" when it has none', async () => {
    await renderRow({ ...base, team_role: null } as Session)
    expect(line('place').children[0]).toHaveTextContent('No role')
  })

  it('holds nothing focusable inside its link: one stop per row', async () => {
    await renderRow({ ...base, context: near } as Session)
    expect(document.querySelector('[data-row-link]')!.querySelectorAll('button, [tabindex], a')).toHaveLength(0)
  })

  it('without the usage bar, a click on the avatar opens the session', async () => {
    const router = await renderRow()
    expect(document.querySelector('[data-avatar-target]')).toBeNull()
    fireEvent.click(document.querySelector('[data-avatar]')!)
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/d/d1/s/s1'))
  })

  it('a finger held on a mark opens its words and does not open the session; a tap opens the session', async () => {
    const router = await renderRow()
    const chip = within(line('name')).getByRole('img', { name: 'Started by muxtower' }) // the strip's; the spacer is hidden
    fireEvent.pointerDown(chip, { pointerType: 'touch', clientX: 5, clientY: 5 })
    await new Promise((r) => setTimeout(r, HOLD_MS + 50))
    expect(chip).toHaveAttribute('data-open')
    // The browser's long-press menu is not the row's either.
    expect(fireEvent.contextMenu(chip)).toBe(false)
    fireEvent.pointerUp(chip, { pointerType: 'touch' })
    fireEvent.click(chip)
    expect(router.state.location.pathname).toBe('/')
    // A plain tap, on the same mark: the session.
    fireEvent.pointerDown(chip, { pointerType: 'touch', clientX: 5, clientY: 5 })
    fireEvent.pointerUp(chip, { pointerType: 'touch' })
    fireEvent.click(chip)
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/d/d1/s/s1'))
  })

  it('names no agent and no source in code: its marks come from the runtime icons and the source registry', () => {
    expect(rowSource).not.toMatch(/claude|codex|gemini|aider|cursor|opencode/i)
    expect(rowSource).not.toMatch(/['"](?:muxtower|tmux|Headless|CLI|Desktop app|Web|SDK|IDE|Mobile app)['"]/)
  })
})
