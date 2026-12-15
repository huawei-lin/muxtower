import { Pin } from 'lucide-react'
import { Button, ICON_BUTTON_SIZE, type ControlSize } from '@/components/ui/button'
import { entryKey } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'

/** Session header button to pin or unpin the current session's tab in one click (even when only one tab is open). */
export function PinTabButton({
  daemonId,
  sessionId,
  name,
  size = 'sm',
}: {
  daemonId: string
  sessionId: string
  name: string
  size?: ControlSize
}) {
  const key = entryKey(daemonId, sessionId)
  const pinned = useSessionTabs((s) => Boolean(s.tabs.find((t) => t.key === key)?.pinned))
  const togglePinTab = useSessionTabs((s) => s.togglePinTab)
  return (
    <Button
      variant={pinned ? 'secondary' : 'ghost'}
      size={ICON_BUTTON_SIZE[size]}
      aria-label={pinned ? 'Unpin tab' : 'Pin tab'}
      aria-pressed={pinned}
      title={pinned ? 'Unpin tab' : 'Pin tab (keep open when opening other sessions)'}
      onClick={() => togglePinTab(key, makeSessionTab(daemonId, sessionId, name))}
    >
      <Pin aria-hidden />
    </Button>
  )
}
