import { Pin, PinOff } from 'lucide-react'
import { DropdownMenuItem } from '@/components/ui/dropdown-menu'
import { entryKey } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'

/** Session menu entry to pin or unpin the current session's tab so subsequent clicks open new tabs beside it. */
export function PinTabMenuItem({ daemonId, sessionId, name }: { daemonId: string; sessionId: string; name: string }) {
  const key = entryKey(daemonId, sessionId)
  const pinned = useSessionTabs((s) => Boolean(s.tabs.find((t) => t.key === key)?.pinned))
  const togglePinTab = useSessionTabs((s) => s.togglePinTab)
  return (
    <DropdownMenuItem
      icon={pinned ? PinOff : Pin}
      detail={pinned ? 'Clicking another session opens a new tab' : 'Keep this tab open when opening other sessions'}
      onSelect={() => togglePinTab(key, makeSessionTab(daemonId, sessionId, name))}
    >
      {pinned ? 'Unpin tab' : 'Pin tab'}
    </DropdownMenuItem>
  )
}
