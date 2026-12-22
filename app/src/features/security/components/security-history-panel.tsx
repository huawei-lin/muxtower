import { useSearch } from '@tanstack/react-router'
import type { DaemonConnection } from '@/lib/api/client'
import { SecurityHistory } from './security-history'

/** The incident `?incident=<id>` names, if it names one (a positive whole number, as the route validates it). */
function incidentOf(value: unknown): number | undefined {
  const n = Number(value)
  return Number.isSafeInteger(n) && n > 0 ? n : undefined
}

/** The history as Settings › Security › History draws it: of `daemon` (the page's hub), opening the incident
 *  the address names (`?incident=<id>`, a Todo row's History). */
export function SecurityHistoryPanel({ daemon }: { daemon: DaemonConnection & { id: string } }) {
  const { incident } = useSearch({ strict: false }) as { incident?: number }
  return <SecurityHistory key={daemon.id} daemon={daemon} incident={incidentOf(incident)} />
}
