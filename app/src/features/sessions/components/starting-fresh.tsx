import { composerNoteLine } from '@/components/ui/composer-field'
import type { Session } from '@/lib/api/types'

/** In place of the message box while a session starts fresh (`Session.fresh_start`): nothing is typed into it
 *  between its clear and its handover (the daemon refuses it meanwhile); what was being written stays a draft. */
export function StartingFresh({ session }: { session: Session }) {
  if (!session.fresh_start) return null
  return (
    <p role="status" data-component="starting fresh" className={composerNoteLine}>
      {session.fresh_start === 'clearing' ? 'Starting fresh… clearing its conversation.' : 'Starting fresh… telling it its role.'}
    </p>
  )
}
