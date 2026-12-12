import { SlidersHorizontal } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { HeaderStrip } from '@/components/ui/header-grid'
import type { PendingAction } from '@/lib/api/types'
import { useDeny } from '../api/use-approval'

/** The agent's own panel (settings, status, usage) is open in the terminal: said in one line, with Esc to close
 *  it. Nothing is asked, so there is no choice to offer: the panel's rows are its own, worked in the terminal. */
export function PanelStrip({ daemonId, sessionId, pending }: { daemonId: string; sessionId: string; pending: PendingAction }) {
  const close = useDeny(daemonId, sessionId)
  return (
    <>
      <HeaderStrip
        icon={<SlidersHorizontal />}
        action={close.isPending ? 'Closing…' : 'Close (Esc)'}
        onClick={close.isPending ? undefined : () => close.mutate()}
      >
        {pending.detail ? `Settings open in the terminal: ${pending.detail}` : 'Settings open in the terminal'}
      </HeaderStrip>
      {close.error ? <Banner tone="error">{close.error.message}</Banner> : null}
    </>
  )
}
