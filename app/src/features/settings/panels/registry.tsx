import { useNavigate } from '@tanstack/react-router'
import type { ComponentType } from 'react'
import { useDaemonMe } from '@/features/daemons/api/use-daemon-me'
import { Diagnostics } from '@/features/daemons/components/diagnostics'
import { InstallApp } from '@/features/install/components/install-app'
import { SearchStatus } from '@/features/palette/components/search-status'
import { PlaybookSettings } from '@/features/playbook/components/playbook-settings'
import { usePushClearAlert } from '@/features/push/api/use-push-log'
import { PUSH_LOG_ANCHOR, PushLog } from '@/features/push/components/push-log'
import { START_MODE_SETTING, TriggersSettings } from '@/features/triggers/components/triggers-settings'
import { DictionarySettings } from '@/features/voice/components/dictionary'
import { SecurityHistoryPanel } from '@/features/security/components/security-history-panel'
import { TtsSettings } from '@/features/voice/components/tts-settings'
import type { MachineSettings } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { findRow } from '../model/page-model'
import { useSettingsPage } from '../model/use-settings-page'
import { SUB_PAGES } from '../model/words'
import { VendorMarksPanel } from './vendor-marks'
import { Car } from './car'
import { ConnectionsPanel } from './connections'
import { DaemonsHere, type OpenPairing } from './daemons-here'
import { JoinPanel, MachinesPanel } from './machines'
import { DevicesPanel, LockedPanel, UsagePanel } from './misc'
import { PlanAccounts } from './plan-accounts'
import { usePlanUsage } from '@/features/plan-usage/api/use-plan-usage'
import { VoiceCommands, useVoiceCommandsSummary } from './voice-commands'

/** What a panel is drawn with: the hubs this device drives (the first is the one whose settings the page shows),
 *  that hub's settings, and a project (the playbook's). */
/** The start mode's catalog key, which the triggers panel shows the way to. */
const START_MODE_KEY = 'triggers.start_mode'

export interface PanelProps {
  onPair?: OpenPairing
  hubs: Daemon[]
  hub?: Daemon
  settings?: MachineSettings
  project?: string
  /** The node the page's per-machine rows are of (the picker); unset: the hub. */
  on?: string
}

/**
 * A block the app draws itself in a group (`GroupView.panels`), by id: its title, the words a search finds it by,
 * and either drawn in the group or (`page`) a sub-page of its own, behind a row with a summary. A panel reads and
 * writes API resources of its own (the dictionary, the playbook, triggers), never a catalog key: only the catalog
 * renderer draws those (the S1 split). An id the app does not know draws nothing.
 */
export interface Panel {
  id: string
  title: string
  words: string
  page?: boolean
  /** It draws its own heading: alone in its group, it is drawn without the group's. */
  titled?: boolean
  /** Of one hub (its own resources): drawn on that hub's machine page too, for it. */
  hub?: boolean
  /** Whether it has anything to show (a sub-page's row is left out otherwise). */
  useShown?: () => boolean
  Component: ComponentType<PanelProps>
  Summary?: ComponentType
}

const withHub =
  (Draw: ComponentType<{ daemonId: string }>): ComponentType<PanelProps> =>
  ({ hub }) =>
    hub ? <Draw daemonId={hub.id} /> : null

function DiagnosticsPanel() {
  const pushAlert = usePushClearAlert()
  return <Diagnostics extra={<PushLog />} extraAnchor={PUSH_LOG_ANCHOR} extraAlerts={pushAlert ? [pushAlert] : []} />
}

/** Triggers, on a page of their own: "the setting" a start action follows is a row of another page, opened there. */
function TriggersPanel({ hub, hubs }: PanelProps) {
  const navigate = useNavigate()
  const { categories } = useSettingsPage()
  const name = useDaemonMe(hub?.id ?? '').data?.daemon_name
  if (!hub) return null
  const at = findRow(categories, START_MODE_KEY)
  // The first hub's start mode is on its category's page (landed on, ringed); another's on that hub's machine page.
  const show =
    hub.id !== hubs.at(0)?.id
      ? () =>
          void navigate({
            to: '/settings/machines/$daemonId/$machine',
            params: { daemonId: hub.id, machine: name ?? hub.name },
            hash: START_MODE_SETTING,
          })
      : at
        ? () => void navigate({ to: '/settings/$category', params: { category: at.category }, search: { focus: START_MODE_KEY } })
        : undefined
  return <TriggersSettings daemonId={hub.id} titled={false} onShowSetting={show} />
}

const Summary = (use: () => string | undefined) => () => <>{use()}</>

const DRAWN: Omit<Panel, 'page'>[] = [
  {
    id: 'plan-accounts',
    title: 'Accounts',
    words: 'plan usage accounts Claude Codex subscriptions limits windows',
    Component: PlanAccounts,
    // A hub that reports no plan usage (older): no accounts to list.
    useShown: () => usePlanUsage().data !== undefined,
  },
  {
    id: 'search-status',
    hub: true,
    title: 'Search index',
    words: 'search index status conversations',
    Component: ({ hub, on }) => (hub ? <SearchStatus daemonId={hub.id} node={on} /> : null),
  },
  {
    id: 'tts-status',
    hub: true,
    title: 'Voice in use',
    words: 'voice speech key month characters preview',
    Component: withHub(TtsSettings),
  },
  {
    id: 'dictionary',
    hub: true,
    title: 'Dictionary',
    words: 'dictionary words names spelling recognition',
    Component: withHub(DictionarySettings),
  },
  {
    id: 'voice-commands',
    title: 'Voice commands',
    words: 'voice commands languages Live speech model',
    Component: VoiceCommands,
    Summary: Summary(useVoiceCommandsSummary),
  },
  { id: 'car', title: 'In the car', words: 'car Bluetooth call audio voice processing next button', Component: Car },
  {
    id: 'playbook',
    hub: true,
    title: 'Team playbook',
    words: 'team playbook instructions project shared',
    Component: ({ hub, project }) => (hub ? <PlaybookSettings daemonId={hub.id} project={project} /> : null),
  },
  {
    id: 'triggers',
    hub: true,
    title: 'Triggers',
    words: 'triggers scripts watch events start sessions',
    Component: TriggersPanel,
  },
  { id: 'machines', title: 'Machines', words: 'machines hub nodes computers joined version update', Component: MachinesPanel },
  { id: 'join', title: 'Join a computer', words: 'join computer node code pair', Component: JoinPanel },
  { id: 'devices', title: 'Paired devices', words: 'devices phones browsers paired revoke QR code', Component: DevicesPanel },
  {
    id: 'history',
    hub: true,
    title: 'History',
    words: 'security history incidents failed sign-ins attempts addresses pairing revoked',
    Component: ({ hub }) => (hub ? <SecurityHistoryPanel daemon={hub} /> : null),
  },
  {
    id: 'vendor-marks',
    hub: true,
    title: 'Use vendor logos',
    words: 'agent runtime icons marks logos',
    Component: withHub(VendorMarksPanel),
  },
  { id: 'install', title: 'Install the app', words: 'install app home screen', Component: () => <InstallApp titled={false} /> },
  { id: 'daemons-here', title: 'Daemons', words: 'daemons pair add forget address', Component: DaemonsHere },
  {
    id: 'connections',
    title: 'Connections',
    words: 'connection path public private internet exposure Tailscale Funnel Cloudflare tunnel proxy LAN encrypted https',
    Component: ConnectionsPanel,
  },
  { id: 'diagnostics', title: 'Diagnostics', words: 'diagnostics errors web usage memory', titled: true, Component: DiagnosticsPanel },
  // Drawn with the diagnostics, in its fold; here for its words.
  { id: 'push-log', title: 'Push log', words: 'push log notifications received', Component: () => null },
  { id: 'usage', title: 'Machine usage', words: 'usage CPU memory screen capture', Component: UsagePanel },
  { id: 'locked', hub: true, title: 'Set by the config file', words: 'config file locked set', Component: LockedPanel },
]

/** Each with whether it is a page of its own (`SUB_PAGES`). */
export const PANELS: Panel[] = DRAWN.map((p) => ({ ...p, page: SUB_PAGES.includes(p.id) }))

export const PANEL_IDS: ReadonlySet<string> = new Set(PANELS.map((p) => p.id))
/** The panels of one hub, drawn on its machine page. */
export const HUB_PANEL_IDS: ReadonlySet<string> = new Set(PANELS.filter((p) => p.hub).map((p) => p.id))
export const panel = (id: string) => PANELS.find((p) => p.id === id)
