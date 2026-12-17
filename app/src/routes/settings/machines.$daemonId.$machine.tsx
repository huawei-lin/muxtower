import { createFileRoute } from '@tanstack/react-router'
import { MachinePage } from '@/features/settings/components/machine-page'

export const Route = createFileRoute('/settings/machines/$daemonId/$machine')({ component: Machine })

function Machine() {
  const { daemonId, machine } = Route.useParams()
  return <MachinePage daemonId={daemonId} machine={machine} />
}
