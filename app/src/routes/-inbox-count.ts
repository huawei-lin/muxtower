import { useInboxItems } from '@/features/inbox/api/use-inbox'
import { openCount } from '@/features/inbox/model/item'
import { usePendingApprovals } from '@/features/triggers/api/use-triggers'
import { usePairedDaemons } from '@/lib/daemons/store'

/** The Inbox's count wherever it shows (the sidebar, the list's header, the page): its open items and the hub's
 *  triggers waiting for the owner's approval, which the page shows above them. The hub is the first daemon, as
 *  for the Inbox. */
export function useInboxCount(): number {
  const hub = usePairedDaemons()[0]
  return openCount(useInboxItems()) + usePendingApprovals(hub?.id ?? '')
}
