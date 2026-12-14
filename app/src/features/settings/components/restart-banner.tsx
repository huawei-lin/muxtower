import { RotateCcw } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { ink } from '@/components/ui/intents'
import type { MachineSettings } from '@/lib/api/types'
import { pendingOf } from '../model/page-model'

/** The one line atop the settings that says what waits for a restart, and on which machine. */
export function RestartBanner({ settings }: { settings?: MachineSettings }) {
  const pending = pendingOf(settings)
  if (!pending) return null
  return (
    <Banner tone="warning">
      <RotateCcw />
      <span>
        {pending.count === 1 ? `${pending.first} applies` : `${pending.count} changes apply`} when muxtower restarts on {pending.machine}:
        restart its service, or stop <code className={ink.code}>muxtower serve</code> and start it again.
      </span>
    </Banner>
  )
}
