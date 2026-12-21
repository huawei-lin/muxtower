import { Connections } from '@/features/connections/components/connections'
import { FailedSignIns } from '@/features/security/components/failed-sign-ins'

/** Settings › This device › How this device reaches each daemon: `features/connections`, a public path with the failed
 *  sign-ins `features/security` counts. */
export const ConnectionsPanel = () => <Connections failures={(daemon) => <FailedSignIns daemon={daemon} />} />
