import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { HOLD_MS, TIP_HOVER_MS } from '@/components/ui/press'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { SessionRow, type RowContext } from './session-row'
import rowSource from './session-row.tsx?raw'
import { ink } from '@/components/ui/intents'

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

async function renderRow(session: Session = base, context?: RowContext) {
  const root = createRootRoute({ component: () => <SessionRow entry={{ key: `${daemon.id}/s1`, daemon, session }} context={context} /> })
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
  it('keeps a goal working between turns', async () => {
    const session = { ...base, goal: 'Continue the experiment' }
    await renderRow({ ...session, state: 'idle', needs_attention: false, pending: null })
    expect(screen.getByRole('img', { name: 'Working' })).toBeInTheDocument()
  })

  it('shows an approval over an active goal', async () => {
    const session = { ...base, goal: 'active' }
    await renderRow(session)
    expect(screen.getByRole('img', { name: 'Needs approval' })).toBeInTheDocument()
  })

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
    expect(document.querySelector('[data-avatar] svg')?.parentElement).toHaveClass('size-4')
    // The state is on the avatar's corner, named.
    expect(screen.getByRole('img', { name: 'Needs approval' })).toBeInTheDocument()
  })

  it('the keyboard’s card lists one item a line, icon and words, the machine among them', async () => {
    await renderRow()
    expect(document.querySelector('[data-mark-card]')).toBeNull()
    fireEvent.keyDown(document, { key: 'Tab' })
    act(() => screen.getByRole('link').focus())
    const items = [...document.querySelectorAll('[data-mark-card] [data-mark-item]')]
    expect(items.map((item) => item.textContent)).toEqual([
      'Notifications: Only when it needs me',
      'Mark read automatically',
      'Machine: build-box',
      'Started by muxtower',
    ])
    for (const item of items) expect(item.querySelector('svg')).not.toBeNull() // an icon, then its words
    expect(document.querySelector('[data-mark-card]')!.className).toContain('flex-col') // one a line
    act(() => screen.getByRole('link').blur())
    expect(document.querySelector('[data-mark-card]')).toBeNull()
  })

  it('the concierge without a role says "concierge" there, faint; with one, its role', async () => {
    await renderRow({ ...base, role: 'concierge', team_role: null } as Session)
    const said = line('place').children[0]!
    expect(said).toHaveTextContent(/^concierge$/)
    for (const c of ink.faint.split(' ')) expect(said.className).toContain(c) // faint, as "No role"
  })

  it('the folder gives way before the role: it shrinks to its icon and its first 5 characters, the role is only capped', async () => {
    await renderRow({ ...base, cwd: '/home/dev/code/acme-launch-plan-with-a-very-long-worktree-name' } as Session)
    const role = line('place').querySelector<HTMLElement>('[data-field="role"]')!
    const folder = line('place').querySelector<HTMLElement>('[data-field="folder"]')!
    expect(folder.className).toContain('shrink-1000')
    expect(folder.style.minWidth).toBe('4.25rem') // folderLeast: no siblings, the name whole (1 + 0.75 + 5 × 0.5)
    expect(role.className).toContain('shrink-0')
    expect(role.style.maxWidth).toBe('calc(100% - 4.75rem)')
  })

  it('among siblings the folder shows the part that tells it apart, its shared head first to give way', async () => {
    await renderRow({ ...base, cwd: '/home/dev/code/acme-web-logo-prompt' } as Session, {
      folders: () => ({ head: 'acme-web-', tail: 'logo-prompt' }),
    })
    const folder = line('place').querySelector<HTMLElement>('[data-field="folder"]')!
    expect(folder.querySelector('[data-tail]')).toHaveTextContent('logo-prompt')
    expect(folder.querySelector('[data-head]')).toHaveAttribute('dir', 'rtl')
    expect(folder.style.minWidth).toBe('5rem') // its head's ellipsis too
  })

  it('without a folder the role has the line', async () => {
    await renderRow({ ...base, cwd: null } as unknown as Session)
    expect(line('place').querySelector('[data-field="folder"]')).toBeNull()
    expect(line('place').querySelector<HTMLElement>('[data-field="role"]')!.style.maxWidth).toBe('100%')
  })

  it('says the model it works with and its effort between the role and the folder, the effort cut last', async () => {
    await renderRow({ ...base, model: 'model-a', in_use: { model: 'model-b', effort: 'high' } } as Session)
    expect([...line('place').children].map((f) => f.getAttribute('data-field'))).toEqual(['role', 'model', 'folder'])
    const model = line('place').querySelector<HTMLElement>('[data-field="model"]')!
    expect(model.querySelector('.sr-only')).toHaveTextContent(/^model-b$/)
    expect(model.querySelector('[data-tail]')).toHaveTextContent('· high')
    expect(model.style.minWidth).toBe('4rem')
    expect(line('place').querySelector('[data-field="folder"]')!.className).toContain('shrink-1000000') // first to give way
  })

  it('leaves the model out while it is not known', async () => {
    await renderRow({ ...base, model: 'model-a', in_use: null } as Session)
    expect(line('place').querySelector('[data-field="model"]')).toBeNull()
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

  describe('the avatar’s tip: how full the context is and the cache’s countdown', () => {
    const NOW = Date.parse('2026-10-25T10:00:00Z')
    const cache = (minutes: number) => ({ ttl_seconds: 3600, expires_at: new Date(NOW + minutes * 60_000).toISOString(), premium: true })
    const tipOf = () => document.querySelector('[data-avatar-tip]')
    const avatar = () => document.querySelector('[data-avatar]')!
    afterEach(() => vi.useRealTimers())
    const pin = () => {
      vi.useFakeTimers({ toFake: ['Date'] })
      vi.setSystemTime(NOW)
    }

    it('opens after a mouse rests on the avatar, and goes on leave', async () => {
      pin()
      await renderRow({ ...base, context: { ...near, cache: cache(13.5) } } as Session) // 12.5 min past the margin
      fireEvent.pointerEnter(avatar(), { pointerType: 'mouse' })
      expect(tipOf()).toBeNull() // not at once
      await vi.waitFor(() => expect(tipOf()).not.toBeNull(), { timeout: TIP_HOVER_MS + 500 })
      expect([...tipOf()!.querySelectorAll('[data-mark-item]')].map((i) => i.textContent)).toEqual([
        'Context 344k of 400k · 86%',
        'Cache expires in 12 min',
      ])
      fireEvent.pointerLeave(avatar(), { pointerType: 'mouse' })
      expect(tipOf()).toBeNull()
    })

    it('says an expired cache since when', async () => {
      pin()
      await renderRow({ ...base, context: { ...near, cache: cache(-4.5) } } as Session)
      fireEvent.pointerEnter(avatar(), { pointerType: 'mouse' })
      await vi.waitFor(() => expect(tipOf()).toHaveTextContent('Cache expired 5 min ago'), { timeout: TIP_HOVER_MS + 500 })
    })

    it('a finger held on the avatar opens it and opens neither the session nor the usage; a tap opens the session', async () => {
      pin()
      const low = { ...near, tokens: 120_000, cache: cache(13) } // under the bar: a tap is the row's
      const router = await renderRow({ ...base, context: low } as Session)
      fireEvent.pointerDown(avatar(), { pointerType: 'touch', clientX: 5, clientY: 5 })
      await new Promise((r) => setTimeout(r, HOLD_MS + 50))
      expect(tipOf()).toHaveTextContent('Context 120k of 400k · 30%')
      expect(fireEvent.contextMenu(avatar())).toBe(false) // the browser's long-press menu, and the row's
      fireEvent.pointerUp(avatar(), { pointerType: 'touch' })
      fireEvent.click(avatar())
      expect(router.state.location.pathname).toBe('/')
      expect(screen.queryByRole('dialog')).toBeNull()
      fireEvent.pointerDown(avatar(), { pointerType: 'touch', clientX: 5, clientY: 5 })
      fireEvent.pointerUp(avatar(), { pointerType: 'touch' })
      fireEvent.click(avatar())
      await vi.waitFor(() => expect(router.state.location.pathname).toBe('/d/d1/s/s1'))
    })

    it('a swipe or cancelled touch on the avatar never opens its tip', async () => {
      await renderRow({ ...base, context: near } as Session)
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
      const start = { pointerType: 'touch', clientX: 60, clientY: 5 }
      fireEvent.pointerDown(avatar(), start)
      fireEvent.pointerMove(avatar(), { ...start, clientX: 10 })
      act(() => vi.advanceTimersByTime(HOLD_MS))
      expect(tipOf()).toBeNull()
      fireEvent.pointerUp(avatar(), start)
      fireEvent.pointerDown(avatar(), start)
      fireEvent.pointerCancel(avatar(), start)
      act(() => vi.advanceTimersByTime(HOLD_MS))
      expect(tipOf()).toBeNull()
    })

    it('with the bar, a held finger opens no usage either', async () => {
      pin()
      await renderRow({ ...base, context: { ...near, cache: cache(13) } } as Session)
      const target = document.querySelector('[data-avatar-target]')!
      fireEvent.pointerDown(target, { pointerType: 'touch', clientX: 5, clientY: 5 })
      await new Promise((r) => setTimeout(r, HOLD_MS + 50))
      fireEvent.pointerUp(target, { pointerType: 'touch' })
      fireEvent.click(target)
      expect(tipOf()).not.toBeNull()
      expect(screen.queryByRole('dialog')).toBeNull()
    })

    it('the keyboard’s card says the same two lines, one item each, after the marks', async () => {
      pin()
      await renderRow({ ...base, context: near } as Session)
      fireEvent.keyDown(document, { key: 'Tab' })
      act(() => screen.getByRole('link').focus())
      const items = [...document.querySelectorAll('[data-mark-card] [data-mark-item]')].map((i) => i.textContent)
      expect(items.slice(-2)).toEqual(['Context 344k of 400k · 86%', 'Cache: unknown'])
    })

    it('without usage data: no tip, and the card holds only the marks', async () => {
      await renderRow()
      fireEvent.pointerEnter(avatar(), { pointerType: 'mouse' })
      await new Promise((r) => setTimeout(r, TIP_HOVER_MS + 100))
      expect(tipOf()).toBeNull()
      expect(line('name').textContent).not.toMatch(/Context|Cache/)
    })
  })

  it('the concierge’s avatar is set apart (by its role, not its name or agent), still drawn as its agent', async () => {
    await renderRow({ ...base, role: 'concierge' } as Session)
    expect(document.querySelector('[data-avatar] [data-accent]')).not.toBeNull()
    expect(document.querySelector('[data-avatar]')!.querySelector('svg, [role="img"]')).not.toBeNull()
  })

  it('any other session’s avatar is plain', async () => {
    await renderRow({ ...base, name: 'Concierge' } as Session)
    expect(document.querySelector('[data-avatar] [data-accent]')).toBeNull()
  })

  it('shows active triggers on a dedicated row line while keeping an idle session idle', async () => {
    await renderRow({
      ...base,
      state: 'idle',
      needs_attention: false,
      pending: null,
      active_triggers: [{ id: 't1', name: 'flowjepa-clip42', instruction: 'Monitor H100 training' }],
    } as Session)
    expect(screen.getByRole('img', { name: 'Idle' })).toBeInTheDocument()
    expect(line('name').querySelector('[data-active-triggers]')).toBeNull()
    const triggerLine = line('triggers')
    const badge = triggerLine.querySelector('[data-active-triggers]')!
    expect(badge).toHaveTextContent('flowjepa-clip42')
    expect(badge).toHaveAttribute('title', 'Active trigger: flowjepa-clip42 — Monitor H100 training')
    expect(triggerLine).toHaveTextContent('Monitor H100 training')
    fireEvent.keyDown(document, { key: 'Tab' })
    act(() => screen.getByRole('link').focus())
    const items = [...document.querySelectorAll('[data-mark-card] [data-mark-item]')].map((el) => el.textContent)
    expect(items[0]).toBe('Active trigger: flowjepa-clip42 — Monitor H100 training')
  })

  it('summarizes multiple active triggers on a row', async () => {
    await renderRow({
      ...base,
      state: 'idle',
      needs_attention: false,
      pending: null,
      active_triggers: [
        { id: 't1', name: 'flowjepa-clip42', instruction: null },
        { id: 't2', name: 'gpu-health', instruction: null },
      ],
    } as Session)
    const triggerLine = line('triggers')
    const badge = triggerLine.querySelector('[data-active-triggers]')!
    expect(badge).toHaveTextContent('2 triggers')
    expect(badge).toHaveAttribute('title', 'Active triggers: flowjepa-clip42\ngpu-health')
    expect(triggerLine).toHaveTextContent('flowjepa-clip42, gpu-health')
  })

  it('names no agent and no source in code: its marks come from the runtime icons and the source registry', () => {
    expect(rowSource).not.toMatch(/claude|codex|gemini|aider|cursor|opencode/i)
    expect(rowSource).not.toMatch(/['"](?:muxtower|tmux|Headless|CLI|Desktop app|Web|SDK|IDE|Mobile app)['"]/)
  })
})
