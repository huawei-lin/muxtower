import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import type { RuntimeInfo, Session } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { SessionOptionsButton } from './session-options-button'

const RUNTIME: RuntimeInfo = {
  name: 'claude-code',
  label: 'Claude Code',
  binary: 'claude',
  available: true,
  has_hooks: true,
  headless: false,
  permission_modes: [
    { id: 'plan', label: 'Plan', dangerous: false },
    { id: 'auto', label: 'Auto', dangerous: false },
    { id: 'bypassPermissions', label: 'Bypass permissions', dangerous: true },
  ],
  default_mode: 'auto',
  supports_model: true,
  models: [
    { id: 'claude-opus-5-5', label: 'Opus 5.5' },
    { id: 'claude-sonnet-5-5', label: 'Sonnet 5.5' },
  ],
  default_model: 'claude-opus-5-5',
  effort_levels: [
    { id: 'low', label: 'Low' },
    { id: 'high', label: 'High' },
    { id: 'max', label: 'Max' },
  ],
  default_effort: 'high',
}

const OTHER_RUNTIME: RuntimeInfo = {
  name: 'antigravity',
  label: 'Antigravity CLI',
  binary: 'agy',
  available: true,
  has_hooks: true,
  headless: false,
  permission_modes: [
    { id: 'plan', label: 'Plan', dangerous: false },
    { id: 'auto', label: 'Auto', dangerous: false },
  ],
  default_mode: 'auto',
  supports_model: true,
  models: [{ id: 'gemini-4-neon-high', label: 'Gemini 4 Neon' }],
  default_model: 'gemini-4-neon-high',
  effort_levels: [{ id: 'high', label: 'High' }],
  default_effort: 'high',
}

function sessionWith(overrides: Partial<Session> = {}): Session {
  const base = wholeSession({
    id: 's1',
    name: 'Main thread',
    cwd: '/srv/app',
    runtime: 'claude-code',
    state: 'idle',
  })
  return {
    ...base,
    permission_mode: 'plan',
    model: 'claude-sonnet-5-5',
    effort: 'low',
    extra_args: ['--verbose'],
    capabilities: { ...base.capabilities, reconfigure: true },
    ...overrides,
  }
}

describe('SessionOptionsButton', () => {
  it('prefills current options and sends POST /reconfigure with updated values', async () => {
    const daemon = addDaemon()
    const sent: unknown[] = []
    server.use(
      http.get(`${DAEMON_URL}/v1/runtimes`, () => HttpResponse.json([RUNTIME])),
      http.post(`${DAEMON_URL}/v1/sessions/s1/reconfigure`, async ({ request }) => {
        const body = await request.json()
        sent.push(body)
        return HttpResponse.json(sessionWith({ permission_mode: 'bypassPermissions', model: 'claude-opus-5-5', effort: 'max' }))
      }),
    )

    const Wrapper = wrapper()
    render(<SessionOptionsButton daemonId={daemon.id} session={sessionWith()} />, { wrapper: Wrapper })
    fireEvent.click(screen.getByRole('button', { name: 'Session options' }))

    const modeSelect = await screen.findByRole('combobox', { name: 'Permission mode' })
    expect(modeSelect).toHaveValue('plan')
    expect(screen.getByRole('combobox', { name: 'Model' })).toHaveValue('claude-sonnet-5-5')
    expect(screen.getByRole('combobox', { name: 'Effort' })).toHaveValue('low')

    fireEvent.change(modeSelect, { target: { value: 'bypassPermissions' } })
    fireEvent.change(screen.getByRole('combobox', { name: 'Model' }), { target: { value: 'claude-opus-5-5' } })
    fireEvent.change(screen.getByRole('combobox', { name: 'Effort' }), { target: { value: 'max' } })
    fireEvent.click(screen.getByRole('button', { name: 'Apply & restart' }))

    await waitFor(() =>
      expect(sent).toEqual([
        {
          permission_mode: 'bypassPermissions',
          model: 'claude-opus-5-5',
          effort: 'max',
          args: ['--verbose'],
        },
      ]),
    )
  })

  it('disables submit while the session is busy and uses immediate save for sleeping sessions', async () => {
    const daemon = addDaemon()
    server.use(http.get(`${DAEMON_URL}/v1/runtimes`, () => HttpResponse.json([RUNTIME])))

    const Wrapper1 = wrapper()
    const { unmount } = render(<SessionOptionsButton daemonId={daemon.id} session={sessionWith({ state: 'busy' })} />, {
      wrapper: Wrapper1,
    })
    fireEvent.click(screen.getByRole('button', { name: 'Session options' }))
    expect(await screen.findByText(/currently working/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Apply & restart' })).toBeDisabled()
    unmount()

    const Wrapper2 = wrapper()
    render(<SessionOptionsButton daemonId={daemon.id} session={sessionWith({ sleeping: true, state: 'idle' })} />, { wrapper: Wrapper2 })
    fireEvent.click(screen.getByRole('button', { name: 'Session options' }))
    await screen.findByRole('combobox', { name: 'Permission mode' })
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
  })

  it('switches agent runtime in place and marks previously used runtimes as resumable', async () => {
    const daemon = addDaemon()
    const sent: unknown[] = []
    server.use(
      http.get(`${DAEMON_URL}/v1/runtimes`, () => HttpResponse.json([RUNTIME, OTHER_RUNTIME])),
      http.post(`${DAEMON_URL}/v1/sessions/s1/reconfigure`, async ({ request }) => {
        sent.push(await request.json())
        return HttpResponse.json(sessionWith({ runtime: 'antigravity', runtime_label: 'Antigravity CLI', handoff_status: 'syncing' }))
      }),
    )

    const Wrapper = wrapper()
    render(<SessionOptionsButton daemonId={daemon.id} session={sessionWith({ runtime_history: ['antigravity'] })} />, { wrapper: Wrapper })
    fireEvent.click(screen.getByRole('button', { name: 'Session options' }))

    const agentSelect = await screen.findByRole('combobox', { name: 'Agent' })
    expect(agentSelect).toHaveValue('claude-code')
    expect(screen.getByRole('option', { name: /Antigravity CLI \(resume previous\)/i })).toBeInTheDocument()

    fireEvent.change(agentSelect, { target: { value: 'antigravity' } })
    expect(screen.getByText(/resumes its previous thread/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Switch & sync' }))

    await waitFor(() =>
      expect(sent).toEqual([
        {
          runtime: 'antigravity',
          permission_mode: 'auto',
          model: 'gemini-4-neon-high',
          effort: 'high',
          args: [],
        },
      ]),
    )
  })

  it('disables submit while context handoff is syncing', async () => {
    const daemon = addDaemon()
    server.use(http.get(`${DAEMON_URL}/v1/runtimes`, () => HttpResponse.json([RUNTIME, OTHER_RUNTIME])))
    const Wrapper = wrapper()
    render(<SessionOptionsButton daemonId={daemon.id} session={sessionWith({ handoff_status: 'syncing' })} />, { wrapper: Wrapper })
    fireEvent.click(screen.getByRole('button', { name: 'Session options' }))
    expect(await screen.findByText(/currently syncing context/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Apply & restart' })).toBeDisabled()
  })
})
