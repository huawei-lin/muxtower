import { ink, look } from '@/components/ui/intents'
import { usePlanUsage } from '@/features/plan-usage/api/use-plan-usage'
import { AccountUsage } from '@/features/plan-usage/components/account-usage'
import { OtherAccounts } from '@/features/plan-usage/components/other-accounts'
import { accountsOf, loginsOf, otherAccountsOf } from '@/features/plan-usage/model/plan-usage'
import { usePlanUsagePrefs } from '@/features/plan-usage/store'
import { useNow } from '@/lib/use-now'

/** Settings › Notifications › Plan usage › Accounts: every account the machines' CLIs are signed into, a row each,
 *  with its windows, its per-model limits and its machines; those only configured accounts read under "Other
 *  accounts". The switch and this device's threshold are rows of the group. */
export function PlanAccounts() {
  const usage = usePlanUsage()
  const threshold = usePlanUsagePrefs((s) => s.threshold)
  const now = useNow()
  const data = usage.data
  if (!data) return null
  if (!data.enabled) return <p className={ink.hint}>Plan usage is off: no machine checks.</p>
  const accounts = accountsOf(data)
  const others = otherAccountsOf(data)
  const logins = loginsOf(data)
  return (
    <div className="flex flex-col gap-2">
      <p className={ink.hint}>The Claude and Codex subscriptions your machines' CLIs are signed into, checked every 5 minutes.</p>
      {accounts.length ? (
        <ul className={`${look.list} flex flex-col`}>
          {accounts.map((a) => (
            <li key={`${a.provider}:${a.account}`} className="p-3">
              <AccountUsage account={a} accounts={accounts} now={now} threshold={threshold} full />
            </li>
          ))}
        </ul>
      ) : !others.length && !logins.length ? (
        <p className={ink.meta}>No machine has reported a signed-in Claude or Codex yet.</p>
      ) : null}
      <OtherAccounts id="plan-usage-others" accounts={others} logins={logins} now={now} threshold={threshold} full />
    </div>
  )
}

/** The Accounts row's summary: how many. */
export function usePlanAccountsSummary(): string | undefined {
  const data = usePlanUsage().data
  if (!data?.enabled) return undefined
  const n = accountsOf(data).length
  return n === 1 ? '1 account' : `${n} accounts`
}
