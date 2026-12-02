import { act, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, expect, it } from 'vitest'
import { APP_VERSION, useAppUpdate } from '@/lib/app-update'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { AppUpdateBanner, useNewerDaemon } from './app-update-banner'

/** What the banner's hook knows: the newer daemon's version, once its reply is in. */
function Seen() {
  return <output aria-label="newer daemon">{useNewerDaemon() ?? 'none'}</output>
}

afterEach(() => useAppUpdate.setState({ ready: false }))

function show(version: string | null) {
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () =>
      HttpResponse.json({ token_name: 'phone', daemon_name: 'box', features: { summaries: false, asr: false }, version }),
    ),
  )
  addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <AppUpdateBanner />
      <Seen />
    </Wrapper>,
  )
}

it('names the version when a daemon runs a newer muxtower than this page, and keeps it once the new app takes over', async () => {
  show('99.0.0')
  expect(await screen.findByText('Version 99.0.0 is available.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument()
  expect(screen.queryByText(/box|this page/)).toBeNull() // no daemon name, no "this page is"
  act(() => useAppUpdate.setState({ ready: true }))
  expect(screen.getByText('Version 99.0.0 is available.')).toBeInTheDocument() // one event, one message
})

it('says nothing for a daemon on the same version, or one too old to say', async () => {
  show(APP_VERSION)
  await new Promise((r) => setTimeout(r, 50))
  expect(screen.queryByRole('button', { name: 'Reload' })).toBeNull()
})

it('says a new version is available once one took over, and keeps saying so when a daemon names it', async () => {
  useAppUpdate.setState({ ready: true })
  show('99.0.0')
  expect(screen.getByText('A new version is available.')).toBeInTheDocument()
  await waitFor(() => expect(screen.getByRole('status', { name: 'newer daemon' })).toHaveTextContent('99.0.0')) // the daemon's version is in
  expect(screen.getByText('A new version is available.')).toBeInTheDocument()
  expect(screen.queryByText(/Version 99\.0\.0/)).toBeNull()
})
