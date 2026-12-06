import { ink } from '@/components/ui/intents'
import { useNodes } from '@/lib/daemons/use-nodes'
import { useDaemonMe } from '../api/use-daemon-me'

export function AccountSettings({ daemonId, node }: { daemonId: string; node?: string }) {
  const me = useDaemonMe(node ? '' : daemonId)
  const nodes = useNodes(daemonId, Boolean(node))
  const accounts = node ? nodes.data?.find((item) => item.name === node)?.accounts : me.data?.accounts
  if (!accounts) return null

  return (
    <section className="flex flex-col gap-2" aria-label="Agent accounts">
      <h2 className={ink.label}>Agent accounts</h2>
      <p className={ink.hint}>Configured in the daemon’s config file.</p>
      {accounts.length ? (
        <ul className="flex flex-col gap-1">
          {accounts.map((account) => (
            <li key={account.id} className={ink.body}>
              {account.label}{' '}
              <span className={ink.aside}>
                · {account.runtime} · {account.id}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className={ink.body}>Default logins only</p>
      )}
    </section>
  )
}
