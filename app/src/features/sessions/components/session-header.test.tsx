import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { http, HttpResponse } from 'msw'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { SessionHeader } from './session-header'

// Made-up session: every field the details list says.
const base = {
  id: 'sess-1234',
  name: 'Plan the launch',
  state: 'idle',
  runtime: 'claude-code',
  runtime_label: 'Claude Code',
  source: 'launched',
  cwd: '/home/me/projects/shop',
  machine: 'build-box',
  team_role: 'worker — the billing page and its tests',
  team_note: 'reports to the lead',
  project: 'acme/shop',
  project_source: 'git remote',
  project_auto: true,
  permission_mode: 'default',
  remote_id: 'remote-5678',
  git: { remote: 'acme/shop', repo: '/home/me/projects/shop', worktree: '/home/me/projects/shop-billing', branch: 'billing' },
  created_at: '2026-11-01T08:00:00Z',
  updated_at: '2026-11-02T09:00:00Z',
  output_at: '2026-11-02T09:00:00Z',
  capabilities: {},
} as unknown as Session

const real = window.matchMedia
afterEach(() => {
  window.matchMedia = real
})

function phone() {
  window.matchMedia = ((query: string) => ({
    matches: true, media: query, addEventListener: () => {}, removeEventListener: () => {},
  })) as unknown as typeof window.matchMedia // prettier-ignore
}

function renderHeader(session: Session, daemonId = 'd1') {
  const root = createRootRoute({ component: () => <SessionHeader daemonId={daemonId} session={session} /> })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
}

const tag = (key: string) => document.querySelector(`[data-tag="${key}"]`)

describe('the session header', () => {
  it.each([false, true])('shows an active goal as Working between turns (phone %s)', async (mobile) => {
    if (mobile) phone()
    const session = { ...base, goal: '复核 “v4” · µ∆√… 👩‍💻' }
    renderHeader(session)
    await screen.findByRole('heading', { name: base.name })
    expect(screen.getByText('Working')).toBeInTheDocument()
    expect(session.state).toBe('idle')
  })

  it('shows the role’s name, the project and the machine as three tags, each with a tooltip', async () => {
    renderHeader(base)
    await screen.findByRole('heading', { name: 'Plan the launch' })
    const tags = [...document.querySelectorAll('[data-tag]')]
    expect(tags.map((t) => t.textContent)).toEqual(['worker', 'acme/shop', 'build-box'])
    expect(tag('role')).toHaveAttribute('title', 'worker — the billing page and its tests')
    expect(tag('project')).toHaveAttribute('title', 'Project: acme/shop')
    expect(tag('machine')).toHaveAttribute('title', 'Machine: build-box')
    expect(screen.getByRole('button', { name: 'Session details' })).toBeInTheDocument()
  })

  it('says them as plain text parted by "·", no pills, then the ⓘ', async () => {
    renderHeader(base)
    await screen.findByRole('heading', { name: 'Plan the launch' })
    const meta = document.querySelector('[data-component="session meta"]')!
    expect(meta.textContent).toBe('worker·acme/shop·build-box')
    expect(meta.querySelectorAll('[data-separator]')).toHaveLength(2)
    for (const t of meta.querySelectorAll('[data-tag]')) {
      expect(t.className).not.toMatch(/\b(rounded|bg-|px-)/) // text, not a pill
      expect(t.matches('.truncate') || t.querySelector('.truncate')).toBeTruthy() // cut with an ellipsis
    }
    // The state, on a wide header, as a badge beside the name.
    expect(screen.getByRole('heading', { name: 'Plan the launch' }).parentElement).toHaveTextContent('Plan the launchIdle')
  })

  it('on a phone, says the state first in the meta line, in words, and not beside the name', async () => {
    phone()
    renderHeader({ ...base, state: 'busy' } as Session)
    await screen.findByRole('heading', { name: 'Plan the launch' })
    const meta = document.querySelector('[data-component="session meta"]')!
    expect(meta.textContent).toBe('Working·worker·acme/shop') // no machine on a phone
    expect(meta.querySelector('[data-tag="machine"]')).toBeNull()
    expect(screen.getByRole('heading', { name: 'Plan the launch' }).parentElement).not.toHaveTextContent('Working')
  })

  it('keeps the machine in the line on a wider screen', async () => {
    renderHeader(base)
    await screen.findByRole('heading', { name: 'Plan the launch' })
    expect(tag('machine')).toHaveTextContent('build-box')
  })

  it('on a phone, still says the machine in the ⓘ', async () => {
    phone()
    renderHeader(base)
    fireEvent.click(await screen.findByRole('button', { name: 'Session details' }))
    const details = await screen.findByRole('dialog', { name: 'Session details' })
    const machine = [...details.querySelectorAll('dt')].find((dt) => dt.textContent === 'Machine')
    expect(machine?.nextElementSibling).toHaveTextContent('build-box')
  })

  it('on a phone with a long state, says the state whole, then the role and the project, in that order', async () => {
    phone()
    renderHeader({ ...base, state: 'needs_answer', needs_attention: true } as Session)
    await screen.findByRole('heading', { name: 'Plan the launch' })
    const meta = document.querySelector('[data-component="session meta"]')!
    // Which facts and in what order; how they give way at 390 px is geometry, left to the browser.
    expect(meta.textContent).toBe('Has a question·worker·acme/shop')
    expect([...meta.querySelectorAll('[data-tag]')].map((t) => t.getAttribute('data-tag'))).toEqual(['role', 'project'])
  })

  it.each([false, true])(
    'says the model it works with and its effort: last in the line, on a phone right after the state (phone %s)',
    async (mobile) => {
      if (mobile) phone()
      renderHeader({ ...base, model: 'model-a', effort: 'low', in_use: { model: 'model-b', effort: 'high' } } as Session)
      await screen.findByRole('heading', { name: 'Plan the launch' })
      const tags = [...document.querySelectorAll('[data-tag]')]
      expect(tags.at(mobile ? 0 : -1)).toBe(tag('model'))
      expect(tag('model')).toHaveClass('shrink') // the last to give way: the others' factors are far larger
      expect(tag('project')).toHaveClass('shrink-1000000')
      expect(tag('model')).toHaveAttribute('title', 'Model: model-b, effort: high')
      expect(tag('model')!.querySelector('.sr-only')).toHaveTextContent(/^model-b$/)
      expect(tag('model')!.querySelector('[data-tail]')).toHaveTextContent('· high')
    },
  )

  it('leaves out a tag it has nothing for, with no placeholder', async () => {
    renderHeader({ ...base, team_role: null, project: null, machine: null, cwd: '' } as Session)
    await screen.findByRole('heading', { name: 'Plan the launch' })
    expect(document.querySelectorAll('[data-tag]')).toHaveLength(0)
    expect(screen.getByRole('button', { name: 'Session details' })).toBeInTheDocument()
  })

  it('opens every detail from the ⓘ, the usual values too', async () => {
    renderHeader(base)
    fireEvent.click(await screen.findByRole('button', { name: 'Session details' }))
    const details = await screen.findByRole('dialog', { name: 'Session details' })
    const pairs = [...details.querySelectorAll('dt')].map((dt) => [dt.textContent, dt.nextElementSibling?.textContent])
    const values = Object.fromEntries(pairs)
    expect(values).toMatchObject({
      Role: 'worker — the billing page and its tests',
      Note: 'reports to the lead',
      Project: 'acme/shop',
      'Project from': 'git remote (worked out by muxtower)',
      Machine: 'build-box',
      Agent: 'Claude Code',
      Folder: '~/projects/shop',
      'Permission mode': 'default',
      'Started by': 'muxtower',
      Repository: 'acme/shop',
      Branch: 'billing',
      Worktree: '~/projects/shop-billing',
      'Session id': 'sess-1234',
      'Remote id': 'remote-5678',
    })
    expect(values.Created).toContain('2026')
    expect(values['Last activity']).toContain('2026')
  })

  it('names the daemon in the ⓘ only where this device pairs with more than one of its own', async () => {
    const { useDaemonsStore } = await import('@/lib/daemons/store')
    useDaemonsStore.setState({ daemons: [] })
    const one = useDaemonsStore.getState().add({ name: 'build-box hub', url: 'http://one.test', token: 't' })
    const daemonOf = async (id: string) => {
      const root = createRootRoute({ component: () => <SessionHeader daemonId={id} session={base} /> })
      const router = createRouter({ routeTree: root, history: createMemoryHistory() })
      const Wrapper = wrapper()
      const view = render(
        <Wrapper>
          <RouterProvider router={router} />
        </Wrapper>,
      )
      fireEvent.click(await screen.findByRole('button', { name: 'Session details' }))
      const details = await screen.findByRole('dialog', { name: 'Session details' })
      const label = [...details.querySelectorAll('dt')].find((dt) => dt.textContent === 'Daemon')
      const shown = label?.nextElementSibling?.textContent ?? null
      view.unmount()
      return shown
    }
    expect(await daemonOf(one.id)).toBeNull()
    useDaemonsStore.getState().add({ name: 'laptop', url: 'http://two.test', token: 't' })
    expect(await daemonOf(one.id)).toBe('build-box hub')
    useDaemonsStore.setState({ daemons: [] })
  })

  it('copies the folder, the session id and the remote id', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    renderHeader(base)
    fireEvent.click(await screen.findByRole('button', { name: 'Session details' }))
    const details = await screen.findByRole('dialog', { name: 'Session details' })
    for (const [label, text] of [
      ['Copy the folder', '/home/me/projects/shop'],
      ['Copy the session id', 'sess-1234'],
      ['Copy the remote id', 'remote-5678'],
    ]) {
      fireEvent.click(within(details).getByRole('button', { name: label }))
      await waitFor(() => expect(writeText).toHaveBeenLastCalledWith(text))
    }
    await waitFor(() => expect(within(details).getAllByRole('button', { name: 'Copied' }).length).toBeGreaterThan(0))
    vi.unstubAllGlobals()
  })

  it('matches the vendor mark by runtime and shape in details, keeping the whole square on a light backing', async () => {
    const daemon = addDaemon()
    const icons: string[] = []
    server.use(
      http.get(DAEMON_URL + '/v1/runtimes/marks', () =>
        HttpResponse.json({ enabled: true, logos: { sample: { shape: 'base', icon: 'colour' } }, unavailable: [], error: null }),
      ),
      http.get(DAEMON_URL + '/v1/runtimes/icons/:id', ({ params }) => {
        icons.push(String(params.id))
        return new HttpResponse('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="24" height="24"/></svg>', {
          headers: { 'Content-Type': 'image/svg+xml' },
        })
      }),
    )
    vi.stubGlobal(
      'URL',
      class extends URL {
        static createObjectURL = () => 'blob:mark'
      },
    )
    try {
      renderHeader({ ...base, runtime: 'sample', runtime_label: 'Sample', runtime_icon: 'base' }, daemon.id)
      fireEvent.click(await screen.findByRole('button', { name: 'Session details' }))
      const details = await screen.findByRole('dialog', { name: 'Session details' })
      await waitFor(() => expect(details.querySelector('dd img')).toHaveClass('size-full', 'object-contain', 'bg-logo'))
      expect(details.querySelector('dd img')).not.toHaveClass('rounded-full')
      expect(icons.filter((id) => id === 'colour')).toHaveLength(1)
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it.each([false, true])('shows active triggers badge with interactive details while staying Idle (phone %s)', async (mobile) => {
    if (mobile) phone()
    renderHeader({
      ...base,
      active_triggers: [{ id: 'trg_1234', name: 'flowjepa-clip42', instruction: 'Check H100 logs & report anomalies' }],
    } as Session)
    await screen.findByRole('heading', { name: base.name })
    expect(screen.getByText('Idle')).toBeInTheDocument()
    const badge = document.querySelector('[data-active-triggers]')!
    expect(badge).toHaveTextContent('flowjepa-clip42')
    expect(badge).toHaveAttribute('title', 'Active trigger: flowjepa-clip42 — Check H100 logs & report anomalies')
    // On a phone, the badge sits on its own header sub-row instead of being crushed inside the narrow meta line.
    const meta = document.querySelector('[data-component="session meta"]')!
    if (mobile) {
      expect(meta.querySelector('[data-active-triggers]')).toBeNull()
      expect(document.querySelector('[data-active-triggers-row] [data-active-triggers]')).toBe(badge)
    } else {
      expect(document.querySelector('[data-active-triggers-row]')).toBeNull()
    }
    // Clicking/tapping the badge opens the trigger details popover (or bottom sheet on a phone).
    fireEvent.click(badge.closest('button')!)
    const triggerPanel = await screen.findByRole('dialog', { name: 'Active trigger' })
    expect(triggerPanel).toHaveTextContent('flowjepa-clip42')
    expect(triggerPanel).toHaveTextContent('Check H100 logs & report anomalies')
    expect(triggerPanel).toHaveTextContent('trg_1234')
    expect(within(triggerPanel).getByRole('link', { name: 'Manage triggers' })).toBeInTheDocument()
    if (mobile) fireEvent.click(within(triggerPanel).getByRole('button', { name: 'Close' }))
    // Session details (ⓘ) also includes both trigger name and instruction.
    fireEvent.click(screen.getByRole('button', { name: 'Session details' }))
    const details = await screen.findByRole('dialog', { name: 'Session details' })
    const triggers = [...details.querySelectorAll('dt')].find((dt) => dt.textContent === 'Triggers')
    expect(triggers?.nextElementSibling).toHaveTextContent('flowjepa-clip42 — Check H100 logs & report anomalies')
  })

  it('opens the same details as a sheet on a phone', async () => {
    phone()
    renderHeader(base)
    fireEvent.click(await screen.findByRole('button', { name: 'Session details' }))
    const sheet = await screen.findByRole('dialog', { name: 'Session details' })
    expect(within(sheet).getByRole('button', { name: 'Close' })).toBeInTheDocument()
    expect(sheet).toHaveTextContent('Permission mode')
    expect(sheet).toHaveTextContent('sess-1234')
  })
})
