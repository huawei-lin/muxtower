import { act, renderHook, waitFor } from '@testing-library/react'
import { expect, it } from 'vitest'
import { useChangeSettings } from '@/features/settings/api/use-settings'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { claude, codex, fakeHub } from '../test/hub'
import { ENABLED_SETTING, usePlanUsage } from './use-plan-usage'

function hooks() {
  const hub = useDaemonsStore.getState().daemons[0].id
  return renderHook(() => ({ usage: usePlanUsage(), change: useChangeSettings(hub) }), { wrapper: wrapper() })
}

it('reads what the hub reports', async () => {
  fakeHub({ enabled: true, accounts: [claude(), codex()] })
  const { result } = hooks()
  await waitFor(() => expect(result.current.usage.data?.accounts?.map((a) => a.provider)).toEqual(['claude', 'codex']))
})

it('turned off from the settings page, it is read again: what the hub now says', async () => {
  const hub = fakeHub({ enabled: true, accounts: [claude()] })
  const { result } = hooks()
  await waitFor(() => expect(result.current.usage.data?.enabled).toBe(true))
  act(() => result.current.change.mutate({ [ENABLED_SETTING]: false }))
  await waitFor(() => expect(result.current.usage.data?.enabled).toBe(false))
  expect(hub.settings).toEqual([{ 'plan_usage.enabled': false }])
})
