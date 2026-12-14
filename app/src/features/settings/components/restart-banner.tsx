import { RotateCcw } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { ink } from '@/components/ui/intents'
import type { MachineSettings } from '@/lib/api/types'
import { pendingOf } from '../model/page-model'

/** The one line atop the settings that says what waits for a restart, and on which machines (each whose
 *  settings the page shows). */
export function RestartBanner({ loaded }: { loaded: (MachineSettings | undefined)[] }) {
  const pending = pendingOf(loaded)
  if (!pending) return null
  return (
    <Banner tone="warning">
      <RotateCcw />
      <span>
        {pending.count === 1 ? `${pending.first} applies` : `${pending.count} changes apply`} when muxtower restarts on{' '}
        {pending.machines.join(', ')}:
        {pending.machines.length > 1 ? 'restart the service on each, or stop ' : 'restart its service, or stop '}
        <code className={ink.code}>muxtower serve</code> and start it again.
      </span>
    </Banner>
  )
}
