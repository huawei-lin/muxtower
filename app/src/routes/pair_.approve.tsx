import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import { ApprovePage } from '@/features/pairing/components/approve-page'
import { useApproveHandoff } from '@/features/pairing/model/approve-handoff'
import { parseApproveHash } from '@/features/pairing/model/request-link'

export const Route = createFileRoute('/pair_/approve')({ component: ApproveRoute })

/** `/pair/approve`: a pairing request's QR opens it (`#r=…&s=…&u=…`), or Approve a device does, to type its code. */
function ApproveRoute() {
  const navigate = useNavigate()
  // Read once: a ticket a scanner in the app handed over, else the address's fragment (then dropped from the
  // address bar and history). Under hash routing (the demo) the fragment is the route's, so only a handoff.
  const [ticket] = useState(() => {
    const handed = useApproveHandoff.getState().take()
    if (handed) return handed
    if (location.hash.startsWith('#/')) return null
    const found = parseApproveHash(location.hash)
    if (found) history.replaceState(history.state, '', location.pathname)
    return found
  })
  return <ApprovePage ticket={ticket} onDone={() => void navigate({ to: '/' })} />
}
