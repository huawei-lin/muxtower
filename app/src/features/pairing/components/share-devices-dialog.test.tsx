import { fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { ShareDevicesDialog } from './share-devices-dialog'

const BUILD = 'https://build-box.example'
const LAB = 'https://lab-pi.example'

beforeEach(() => {
  useDaemonsStore.setState({ daemons: [] })
  useDaemonsStore.getState().add({ name: 'build-box', url: BUILD, token: 'tok-build' })
  useDaemonsStore.getState().add({ name: 'lab-pi', url: LAB, token: 'tok-lab' })
})

const limited = (seconds: string) => () => HttpResponse.json({ detail: 'too many' }, { status: 429, headers: { 'Retry-After': seconds } })

it('names a daemon that gives no code for now, with its wait, beside the codes of the others', async () => {
  server.use(
    http.post(`${BUILD}/v1/pair/codes`, limited('43')),
    http.post(`${LAB}/v1/pair/codes`, () => HttpResponse.json({ code: 'LABB-CODE', expires_at: '2026-12-22T12:00:00Z' })),
  )
  render(<ShareDevicesDialog />, { wrapper: wrapper() })
  fireEvent.click(screen.getByRole('button', { name: 'Add another device' }))
  expect(await screen.findByText('LABB-CODE')).toBeInTheDocument()
  expect(screen.getByText('build-box: too many pairing codes asked for; try again in 43 s')).toBeInTheDocument()
})

it('does not say that no daemon answered when they did, with a wait', async () => {
  server.use(
    http.post(`${BUILD}/v1/pair/codes`, limited('1790')),
    http.post(`${LAB}/v1/pair/codes`, () => HttpResponse.error()),
  )
  render(<ShareDevicesDialog />, { wrapper: wrapper() })
  fireEvent.click(screen.getByRole('button', { name: 'Add another device' }))
  expect(await screen.findByText('build-box: too many pairing codes asked for; try again in 30 min')).toBeInTheDocument()
  expect(screen.queryByText('No paired daemon answered.')).toBeNull()
})
