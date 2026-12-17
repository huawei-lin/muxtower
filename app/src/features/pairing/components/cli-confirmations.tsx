import { Check, ShieldQuestionMark, X } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import type { CliConfirmation } from '@/lib/api/types'
import { usePairedDaemons } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { cn } from '@/lib/cn'
import { useCliConfirmations, useDecideConfirmation } from '../api/use-cli-confirmations'

/**
 * One thing the muxtower command asks, waiting for the owner: what it does (a pairing code's own code, to match
 * the terminal's), and that only the owner at that machine's terminal should allow it, as an agent there can
 * read the command's token and ask too. Allowed, the daemon does it; denied, nothing is done.
 */
export function CliConfirmationCard({ daemon, confirmation }: { daemon: Daemon; confirmation: CliConfirmation }) {
  const decide = useDecideConfirmation(daemon.id)
  const failed = decide.data?.state === 'failed' ? decide.data.error : null
  const denying = decide.isPending && decide.variables?.allow === false
  const allowing = decide.isPending && decide.variables?.allow === true
  return (
    <li
      className={`${look.alertCard} flex flex-col gap-2 p-3`}
      data-component="cli-confirmation"
      aria-label={`Allow: ${confirmation.what}`}
    >
      <div className="flex items-center gap-1.5">
        <ShieldQuestionMark aria-hidden className="size-4" />
        <span className={ink.strong}>Allow the muxtower command on {daemon.name}?</span>
      </div>
      <p className={ink.body}>It asks to {confirmation.what}.</p>
      {confirmation.code ? (
        <p className={ink.readout} aria-label="Its code">
          {confirmation.code}
        </p>
      ) : null}
      <p className={ink.hint}>
        Allow it only if you are at that machine's terminal now and asked for it yourself
        {confirmation.code ? ', and the terminal shows the same code' : ''}: an agent there can ask too.
      </p>
      {decide.error ? <Banner tone="error">{decide.error.message}</Banner> : null}
      {failed ? <Banner tone="error">Allowed, but it failed: {failed}</Banner> : null}
      <div className="flex justify-end gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={decide.isPending}
          onClick={() => decide.mutate({ id: confirmation.id, allow: false })}
        >
          <X /> {denying ? 'Denying…' : 'Deny'}
        </Button>
        <Button variant="primary" size="sm" disabled={decide.isPending} onClick={() => decide.mutate({ id: confirmation.id, allow: true })}>
          <Check /> {allowing ? 'Allowing…' : 'Allow'}
        </Button>
      </div>
    </li>
  )
}

function DaemonConfirmations({ daemon }: { daemon: Daemon }) {
  const asked = useCliConfirmations(daemon.id)
  return (
    <>
      {(asked.data ?? []).map((c) => (
        <CliConfirmationCard key={c.id} daemon={daemon} confirmation={c} />
      ))}
    </>
  )
}

/** Every paired daemon's waiting asks of the muxtower command, as cards; nothing when none waits. */
export function CliConfirmations({ className }: { className?: string }) {
  const daemons = usePairedDaemons()
  return (
    <ul aria-label="The muxtower command asks" className={cn('flex flex-col gap-2 empty:hidden', className)}>
      {daemons.map((d) => (
        <DaemonConfirmations key={d.id} daemon={d} />
      ))}
    </ul>
  )
}
