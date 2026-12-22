import type { Session } from '@/hub/types'
import { expect, it } from 'vitest'
import { launchNav } from '@/state/launch'
import { current, initialNav } from '@/state/model'
import { NOW, appState, session, waiting } from '@/test/fixtures'
import { homeAct, homeRows } from './home'
import { menuAct } from '.'
import { layout, sessionAct, sessionView } from './session'

it('home lists the longest wait first, then machines with the hub first', () => {
  const state = appState([
    session('idle-1', { machine: 'zeta' }),
    waiting('late', '2026-10-18T11:59:00Z'),
    waiting('early', '2026-10-18T11:00:00Z', { machine: null }),
  ])
  expect(homeRows(state, NOW).map((r) => r.id)).toEqual(['s:early', 's:late', 'divider', 'g:hub', 'g:box', 'g:zeta'])
})

it('a machine is shown by its label, still grouped by its name', () => {
  const state = appState([session('a', { machine: 'build-box', machine_label: 'Lab' }), session('b', { machine: 'build-box' })])
  const row = homeRows(state, NOW).find((r) => r.id === 'g:build-box')
  expect(row?.text).toContain('@Lab')
})

it('home opens what the cursor is on; back leaves the app', () => {
  const state = appState([waiting('a', '2026-10-18T11:00:00Z')])
  const opened = homeAct(state, 'select', NOW)
  expect(current(opened.nav)).toEqual({ screen: 'session', id: 'a' })
  expect(opened.nav.lastOpened).toBe('a')
  expect(homeAct(state, 'back', NOW).command).toEqual({ type: 'exit' })
})

it('approving takes two taps on the same choice', () => {
  const nav = { ...initialNav(), stack: [{ screen: 'home' as const }, { screen: 'session' as const, id: 'a' }] }
  let state = appState([waiting('a', '2026-10-18T11:00:00Z')], { nav })
  const first = sessionAct(state, 'a', 'select')
  expect(first.command).toBeUndefined()
  expect(first.nav.armed).toBe('allow')
  state = { ...state, nav: first.nav }
  expect(sessionView(state, 'a', NOW).footer).toBe('tap again: Yes')
  const moved = sessionAct(state, 'a', 'down')
  expect(moved.nav.armed).toBeNull()
  expect(sessionAct(state, 'a', 'select').command).toEqual({ type: 'approve', id: 'a', option: 'allow' })
})

it('a session shows the prompt, the choices and then the reply, paged', () => {
  const reply = Array.from({ length: 30 }, (_, i) => `line ${i} of a long reply`).join('\n')
  const s = waiting('a', '2026-10-18T11:00:00Z', { last_message: reply })
  const { lines, choices } = layout(s)
  expect(lines[0]).toContain('BASH')
  expect(choices.map((c) => c.label)).toEqual(['Yes', 'No'])
  const nav = { ...initialNav(), stack: [{ screen: 'session' as const, id: 'a' }] }
  let state = appState([s], { nav })
  for (const action of ['down', 'down', 'down'] as const) state = { ...state, nav: sessionAct(state, 'a', action).nav }
  const view = sessionView(state, 'a', NOW)
  expect(view.body.some((l) => l.includes('>'))).toBe(false)
  expect(view.footer).toMatch(/^\d\/\d · /)
})

it('the menu denies only what is pending', () => {
  const nav = { ...initialNav(), stack: [{ screen: 'session' as const, id: 'a' }] }
  expect(menuAct(appState([waiting('a', '2026-10-18T11:00:00Z')], { nav }), 1).command).toEqual({ type: 'deny', id: 'a' })
  expect(menuAct(appState([session('a')], { nav }), 1).notice).toBe('Nothing to deny')
  const failed = waiting('a', '2026-10-18T11:00:00Z', {
    state: 'error',
    pending: { state: 'error', detail: 'Slow down.', error: { kind: 'rate_limited', since: '2026-10-18T11:00:00Z' } },
  })
  expect(menuAct(appState([failed], { nav }), 1).notice).toBe('Nothing to deny')
  expect(layout(failed).lines[0]).toBe('Rate limited: Slow down.')
  expect(menuAct(appState([session('a')]), 2).notice).toBe('Open a session first')
})

it('launch opens the one session that needs the owner, else returns to the last place', () => {
  const one = launchNav(initialNav(), [waiting('a', '2026-10-18T11:00:00Z'), session('b')], 'hub')
  expect(current(one)).toEqual({ screen: 'session', id: 'a' })
  const back = launchNav({ ...initialNav(), lastOpened: 'b' }, [session('b')], 'hub')
  expect(current(back)).toEqual({ screen: 'home' })
  expect(back.cursors.home).toBe('g:box')
})

it('the assistant is pinned first and kept out of the waiting list and the groups', () => {
  const state = appState([
    session('helper', { role: 'concierge', needs_attention: true, state: 'needs_answer' }),
    waiting('w', '2026-10-18T11:00:00Z'),
  ])
  const ids = homeRows(state, NOW).map((r) => r.id)
  expect(ids).toEqual(['s:helper', 's:w', 'divider', 'g:box'])
  expect(homeRows(state, NOW).find((r) => r.id === 'g:box')?.text).toContain('1 · 1 needs you')
})

it('says a turn ended without answering the owner, and where to retry', () => {
  const asked = session('a', { unanswered: { text: 'What does this screenshot show?', images: 0 } })
  expect(layout(asked).lines.join(' ')).toContain('No reply: the agent ended the turn without answering.')
  expect(layout(session('b')).lines.join(' ')).not.toContain('No reply')
})

it('directs the owner to the app for a held message that needs a decision', () => {
  const held = session('a', { held_inputs: [{ id: 'h1', delivery: 'owner' }] })
  expect(layout(held).lines.join(' ')).toContain('A held message is waiting for you in the app.')
})

it('a trigger its agent made waiting for approval: it needs you, said with its instruction, approved only in the app', () => {
  const ask = { id: 't1', name: 'acme-web-releases', instruction: 'Read the acme/web release notes.' }
  const asking = session('a', { state: 'busy', needs_you: true, trigger_approvals: [ask] })
  const state = appState([asking, session('b')])
  expect(homeRows(state, NOW).map((r) => r.id)[0]).toBe('s:a')
  const { lines, choices } = layout(asking)
  expect(lines.join(' ')).toContain('Trigger approval: acme-web-releases Read the acme/web release notes. Approve or reject it in the app.')
  expect(choices).toEqual([]) // nothing to pick here
})

it('a trust prompt suggests nothing: the hub recommends no choice, so none is marked', () => {
  const trust = waiting('a', '2026-10-18T11:00:00Z', {
    state: 'needs_trust',
    pending: {
      state: 'needs_trust',
      tool_name: null,
      detail: '/srv/acme/plan-the-launch',
      options: [
        { key: '1', label: 'No, exit' },
        { key: '2', label: 'Yes, I trust this folder' },
      ],
      recommended: null,
    },
  } as Partial<Session>)
  const { lines, choices } = layout(trust)
  expect(choices.map((c) => c.label)).toEqual(['No, exit', 'Yes, I trust this folder'])
  expect(lines.some((l) => l.includes('(suggested)'))).toBe(false)
})
