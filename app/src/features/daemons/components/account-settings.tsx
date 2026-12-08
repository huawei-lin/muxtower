import { Banner } from '@/components/ui/banner'
import { AccountLoginAction, useAccountStatuses } from '@/features/account-login'
import { ApiError } from '@/lib/api/client'
import { ink } from '@/components/ui/intents'
import { useNodes } from '@/lib/daemons/use-nodes'
import { useDaemonMe } from '../api/use-daemon-me'

export function AccountSettings({ daemonId, node }: { daemonId: string; node?: string }) {
  const me = useDaemonMe(node ? '' : daemonId)
  const nodes = useNodes(daemonId, Boolean(node))
  const accounts = node ? nodes.data?.find((item) => item.name === node)?.accounts : me.data?.accounts
  const statuses = useAccountStatuses(daemonId, node, Boolean(accounts?.length))
  if (!accounts) return null

  return (
    <section className="flex flex-col gap-2" aria-label="Agent accounts">
      <h2 className={ink.label}>Agent accounts</h2>
      {statuses.error instanceof ApiError && statuses.error.status === 409 ? (
        <Banner tone="warning">{statuses.error.message}</Banner>
      ) : null}
      <p className={ink.hint}>Configured in the daemon’s config file.</p>
      {accounts.length ? (
        <ul className="flex flex-col gap-1">
          {accounts.map((account) => {
            const current = statuses.data?.find((item) => item.id === account.id && item.runtime === account.runtime)
            const status = current?.status
            return (
              <li key={account.id} className="flex flex-wrap items-center gap-2">
                <span className={ink.body}>{current?.label ?? account.label}</span>
                <span className={ink.aside}>
                  · {account.runtime} · {account.id}
                  {status ? ` · ${status === 'present' ? 'Signed in' : status}` : ''}
                </span>
                <AccountLoginAction
                  target={{ daemonId, node, runtime: account.runtime, account: account.id }}
                  available={status === 'missing' || status === 'expired'}
                />
              </li>
            )
          })}
        </ul>
      ) : (
        <p className={ink.body}>Default logins only</p>
      )}
    </section>
  )
}
