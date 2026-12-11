import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { useRef, useState } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import { useTokenMenu } from '@/components/ui/token-menu'
import type { SlashCommand } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useSlashSource } from './use-slash-source'

const at = (hour: number) => new Date(Date.UTC(2026, 2, 1, hour)).toISOString()
const cmd = (runtime: string, command: string, text: string, uses: number, hour: number): SlashCommand => ({
  runtime, command, text, uses, last_used: at(hour),
}) // prettier-ignore

let kept: SlashCommand[] = []
const deleted: string[] = []

beforeEach(() => {
  addDaemon()
  deleted.length = 0
  kept = [
    cmd('claude-code', 'compact', '/compact', 4, 1), cmd('claude-code', 'model', '/model opus', 3, 2),
    cmd('claude-code', 'clear', '/clear', 3, 5), cmd('claude-code', 'cost', '/cost', 1, 9),
    cmd('codex', 'status', '/status', 2, 1),
  ] // prettier-ignore
  server.use(
    http.get(`${DAEMON_URL}/v1/slash-commands`, ({ request }) => {
      const runtime = new URL(request.url).searchParams.get('runtime')
      return HttpResponse.json({ commands: kept.filter((c) => c.runtime === runtime && c.uses >= 2) })
    }),
    http.delete(`${DAEMON_URL}/v1/slash-commands/:runtime/:command`, ({ params }) => {
      deleted.push(`${params.runtime as string}/${params.command as string}`)
      kept = kept.filter((c) => !(c.runtime === params.runtime && c.command === params.command))
      return new HttpResponse(null, { status: 204 })
    }),
  )
})

/** A message box with the slash menu, as `InputBar` has it: Enter goes to the menu first, else sends. */
function Box({ runtime, onSend }: { runtime: string; onSend: (text: string) => void }) {
  const el = useRef<HTMLTextAreaElement>(null)
  const [value, setValue] = useState('')
  const menu = useTokenMenu(useSlashSource(runtime), el, value, setValue)
  return (
    <>
      <textarea
        ref={el}
        aria-label="box"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onSelect={menu.sync}
        onKeyDown={(e) => {
          if (menu.onKeyDown(e)) return
          if (e.key === 'Enter') onSend(value)
        }}
      />
      {menu.menu}
    </>
  )
}

const Wrap = wrapper()
const box = () => screen.getByRole('textbox', { name: 'box' }) as HTMLTextAreaElement
const type = (value: string) => {
  box().focus()
  fireEvent.change(box(), { target: { value } })
  box().setSelectionRange(value.length, value.length)
  fireEvent.select(box())
}
const rows = () => screen.queryAllByRole('option').map((o) => o.textContent?.replace(/\d+×$/, '').trim())

function setup(runtime = 'claude-code') {
  const onSend = vi.fn()
  render(
    <Wrap>
      <Box runtime={runtime} onSend={onSend} />
    </Wrap>,
  )
  return onSend
}

it('opens on / in the empty box with those used twice or more, ranked, and filters as typed', async () => {
  setup()
  type('/')
  await waitFor(() => expect(rows()).toEqual(['/compact', '/clear', '/model opus']))
  type('/c')
  expect(rows()).toEqual(['/compact', '/clear']) // not /cost: used once
  type('/x')
  expect(screen.queryByRole('listbox')).toBeNull() // nothing matches: nothing shows
  type('hi /')
  expect(screen.queryByRole('listbox')).toBeNull()
})

it('keeps each runtime apart', async () => {
  setup('codex')
  type('/')
  await waitFor(() => expect(rows()).toEqual(['/status']))
})

it('shows nothing while no command was used twice', async () => {
  kept = [cmd('claude-code', 'cost', '/cost', 1, 9)]
  setup()
  type('/')
  await new Promise((r) => setTimeout(r, 50))
  expect(screen.queryByRole('listbox')).toBeNull()
})

it('Enter puts the last full text in the box and sends nothing; Enter again sends it', async () => {
  const onSend = setup()
  type('/')
  await waitFor(() => expect(rows()).toHaveLength(3))
  fireEvent.keyDown(box(), { key: 'ArrowDown' })
  fireEvent.keyDown(box(), { key: 'ArrowDown' })
  fireEvent.keyDown(box(), { key: 'Enter' })
  expect(box().value).toBe('/model opus ')
  expect(onSend).not.toHaveBeenCalled()
  expect(screen.queryByRole('listbox')).toBeNull()
  fireEvent.keyDown(box(), { key: 'Enter' })
  expect(onSend).toHaveBeenCalledWith('/model opus ')
})

it('a tap inserts it too, and sends nothing', async () => {
  const onSend = setup()
  type('/')
  await waitFor(() => expect(rows()).toHaveLength(3))
  fireEvent.click(screen.getByRole('option', { name: /\/clear/ }))
  expect(box().value).toBe('/clear ')
  expect(onSend).not.toHaveBeenCalled()
})

it('Esc closes it, and the box keeps what was typed', async () => {
  const onSend = setup()
  type('/co')
  await waitFor(() => expect(rows()).toEqual(['/compact']))
  fireEvent.keyDown(box(), { key: 'Escape' })
  expect(screen.queryByRole('listbox')).toBeNull()
  expect(box().value).toBe('/co')
  expect(onSend).not.toHaveBeenCalled()
})

it('its × forgets it on the hub, without picking it', async () => {
  setup()
  type('/')
  await waitFor(() => expect(rows()).toHaveLength(3))
  fireEvent.click(screen.getByRole('button', { name: 'Forget /clear' }))
  await waitFor(() => expect(rows()).toEqual(['/compact', '/model opus']))
  expect(deleted).toEqual(['claude-code/clear'])
  expect(box().value).toBe('/')
})
