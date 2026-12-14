import { useState } from 'react'
import { Disclosure } from '@/components/ui/disclosure'
import { ink, look } from '@/components/ui/intents'
import type { MachineLogin, PlanAccount } from '@/lib/api/types'
import { accountName, accountTone, LOGIN_STATE, pressing, pressingText, providerName } from '../model/plan-usage'
import { usePlanUsagePrefs } from '../store'
import { AccountUsage, toneInk } from './account-usage'

/**
 * The plans only configured accounts (`[[accounts]]`) read, and those a machine cannot read now (signed out, an
 * expired login): folded under "Other accounts" until opened, then as this device left it. Folded, an account
 * that is limited or at the threshold still says so in one line beside the heading, so a real limit is never
 * hidden. Nothing when there are none. `id`: one per place it is shown (the chip's popover, Daemons).
 */
export function OtherAccounts({
  id,
  accounts,
  logins,
  now,
  threshold,
  full = false,
  openWhenPressing = false,
}: {
  id: string
  accounts: PlanAccount[]
  logins: MachineLogin[]
  now: number
  threshold: number
  full?: boolean
  /** Open, whatever this device left it as, while one of them is at the threshold or limited (the chip's details:
   *  it is why the chip warns); a choice made here then holds while it is shown. */
  openWhenPressing?: boolean
}) {
  const kept = usePlanUsagePrefs((s) => s.othersOpen)
  const setOpen = usePlanUsagePrefs((s) => s.setOthersOpen)
  const [chosen, setChosen] = useState<boolean>()
  if (!accounts.length && !logins.length) return null
  const open = chosen ?? (kept || (openWhenPressing && pressing(accounts, threshold).length > 0))
  const change = (next: boolean) => {
    setChosen(next)
    setOpen(next)
  }
  const urgent = open ? [] : pressing(accounts, threshold)
  const summary = urgent.length ? (
    <ul className="flex min-w-0 flex-col" aria-label="Accounts at a limit">
      {urgent.map((a) => (
        <li key={`${a.provider}:${a.account}`} className={`${ink.meta} truncate`}>
          <span className={ink.strong}>{accountName(a, accounts)}</span>{' '}
          <span className={toneInk[accountTone(a, threshold)]}>{pressingText(a, now)}</span>
        </li>
      ))}
    </ul>
  ) : null
  return (
    <Disclosure id={id} title="Other accounts" level={3} open={open} onOpenChange={change} aside={summary}>
      {accounts.length ? (
        <ul className={full ? `${look.list} flex flex-col` : 'flex flex-col gap-4'}>
          {accounts.map((a) => (
            <li key={`${a.provider}:${a.account}`} className={full ? 'p-3' : undefined}>
              <AccountUsage account={a} accounts={accounts} now={now} threshold={threshold} full={full} heading="h4" />
            </li>
          ))}
        </ul>
      ) : null}
      {logins.length ? (
        <ul className="flex flex-col gap-1" aria-label="Accounts not read">
          {logins.map((l) => (
            <li key={`${l.machine}:${l.runtime}:${l.account_id}`} className={ink.meta}>
              <span className={ink.strong}>
                {providerName(l)} · {l.account_label}
              </span>{' '}
              on {l.machine}: {LOGIN_STATE[l.state]}
            </li>
          ))}
        </ul>
      ) : null}
    </Disclosure>
  )
}
