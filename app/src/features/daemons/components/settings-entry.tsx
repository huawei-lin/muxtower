import { Link } from '@tanstack/react-router'
import { Settings } from 'lucide-react'
import { Dot } from '@/components/ui/indicators'
import { navItemClass } from '@/components/ui/nav'
import { useAnyUpdateNotice } from '../api/use-update-notice'
import { useDaemonsNeedALook } from '../hooks/use-daemons-need-a-look'

/** The sidebar's Settings entry: a dot when a daemon wants a look (unreachable, removed this device, a node to
 *  update), else a smaller, quiet one when a newer muxtower is worth mentioning (never more than that). */
export function SettingsEntry({ replace }: { replace: boolean }) {
  const needsALook = useDaemonsNeedALook()
  const update = useAnyUpdateNotice()
  const title = needsALook ?? (update ? `${update.name}: muxtower ${update.notice.latest} is available` : undefined)
  return (
    <Link to="/settings" replace={replace} className={navItemClass} title={title}>
      <Settings aria-hidden /> Settings
      {needsALook ? <Dot tone="warning" className="ml-auto" /> : update ? <Dot tone="muted" className="ml-auto size-2" /> : null}
    </Link>
  )
}
