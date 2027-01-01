import type { ComponentType } from 'react'
import { Button } from '@/components/ui/button'
import { reloadApp } from '@/lib/reload-app'
import { useControlSize } from '@/lib/use-control-size'
import { ink } from '@/components/ui/intents'
import { Segmented } from '@/components/ui/segmented'
import { Select } from '@/components/ui/select'
import { SettingRow, type SettingScope } from '@/components/ui/setting-row'
import { Switch } from '@/components/ui/switch'
import { pushSupport, usePushEnabled, useSetPushDone, useTogglePush } from '@/features/push/api/use-push'
import { usePlanUsage } from '@/features/plan-usage/api/use-plan-usage'
import { THRESHOLDS, usePlanUsagePrefs } from '@/features/plan-usage/store'
import { useChipSwitchPrefs } from '@/features/sessions/store'
import { useSessionTabs } from '@/features/sessions/tabs-store'
import { useLiveAudio, type MicSource } from '@/features/voice/live/audio-prefs'
import { liveDetails, setLiveDetails } from '@/features/voice/live/feedback'
import { useDaemonsStore } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { EXTERNAL_BROWSERS, useExternalLinkPrefs, type ExternalBrowser } from '@/lib/external-links'
import { useShallow } from 'zustand/react/shallow'
import { useState } from 'react'
import type { DeviceRowSpec } from './page-model'

/** A row of this device's, as drawn: its `SettingRow` with the control that reads and writes it here. */
export type DeviceRow = DeviceRowSpec & { Row: ComponentType<{ scope?: SettingScope }> }

const PUSH_OFF = {
  insecure: 'Notifications need HTTPS: put the daemon behind Tailscale serve, a Cloudflare Tunnel or Caddy.',
  unsupported: 'This browser cannot receive push notifications. On iPhone, add the app to the Home Screen first.',
} as const

/** The daemons this device is paired with (its own, not a hub's nodes): push is asked of each. */
const usePushDaemons = () => useDaemonsStore(useShallow((s) => s.daemons.filter((d) => !d.via && d.token && !d.rejected)))

/** What a switch says of its last change: its daemon's id, and what went wrong (null: it went through). */
type Report = (daemonId: string, error: string | null) => void

function PushSwitch({ daemon, label, report }: { daemon: Daemon; label: string; report: Report }) {
  const enabled = usePushEnabled(daemon.id)
  const toggle = useTogglePush(daemon.id)
  return (
    <Switch
      checked={enabled.data ?? false}
      disabled={enabled.isPending || toggle.isPending}
      onCheckedChange={(on) =>
        toggle.mutate(on, { onSuccess: () => report(daemon.id, null), onError: (e) => report(daemon.id, e.message) })
      }
      aria-label={label}
    />
  )
}

function DoneSwitch({ daemon, label, report }: { daemon: Daemon; label: string; report: Report }) {
  const enabled = usePushEnabled(daemon.id)
  const setDone = useSetPushDone(daemon.id)
  return (
    <Switch
      checked={daemon.pushDone ?? true}
      disabled={!enabled.data || setDone.isPending}
      onCheckedChange={(on) =>
        setDone.mutate(on, { onSuccess: () => report(daemon.id, null), onError: (e) => report(daemon.id, e.message) })
      }
      aria-label={label}
    />
  )
}

/** The errors of a row's switches, one per daemon, said under the row (named by its daemon where there are
 *  several). */
function useErrors(daemons: Daemon[]) {
  const [errors, setErrors] = useState<Record<string, string>>({})
  const report: Report = (id, error) => setErrors(({ [id]: _, ...rest }) => (error === null ? rest : { ...rest, [id]: error }))
  const said = daemons
    .filter((d) => errors[d.id])
    .map((d) => (daemons.length > 1 ? `${d.name}: ${errors[d.id]}` : errors[d.id]))
    .join(' · ')
  return { report, error: said || undefined }
}

/** One switch per paired daemon, each named by it where there are several. */
function PerDaemon({ daemons, label, Each, report }: { daemons: Daemon[]; label: string; Each: typeof PushSwitch; report: Report }) {
  if (daemons.length === 1) return <Each daemon={daemons[0]} label={label} report={report} />
  return (
    <span className="grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1">
      {daemons.map((d) => (
        <span key={d.id} className="contents">
          <span className={ink.meta}>{d.name}</span>
          <Each daemon={d} label={`${label}: ${d.name}`} report={report} />
        </span>
      ))}
    </span>
  )
}

const PUSH: DeviceRowSpec = {
  key: 'device.push',
  group: 'notifications.device',
  label: 'Notify me when an agent needs you',
  help: 'A push notification on this device for an approval, a question or an error.',
}
const PUSH_DONE: DeviceRowSpec = {
  key: 'device.push_done',
  group: 'notifications.device',
  label: 'Also when an agent finishes',
  help: 'A quieter one when a session finishes its task.',
}
const THRESHOLD: DeviceRowSpec = {
  key: 'device.plan_threshold',
  group: 'notifications.plan_usage',
  label: 'Highlight from',
  help: "A plan window this full shows in the header's colours.",
}
const WHEEL: DeviceRowSpec = {
  key: 'device.chips_wheel',
  group: 'sessions.list',
  label: 'Switch chips with a sideways wheel',
  help: "A mouse's thumb wheel, or Shift and the wheel, over the list picks the chip before or after. [ and ] do it from the keyboard.",
}
const SESSION_TABS: DeviceRowSpec = {
  key: 'device.session_tabs',
  group: 'sessions.list',
  label: 'Open sessions in tabs',
  help: 'Show a tab bar above the session pane on wide screens once two tabs are open (or one is pinned). Click replaces an unpinned tab; pinning a tab, middle-click, Cmd/Ctrl+click, or the row menu opens a new tab.',
}
const MIC: DeviceRowSpec = {
  key: 'device.live_mic',
  group: 'voice.live',
  label: 'Microphone',
  help: 'What Live listens with. Applies the next time Live starts.',
}
const RELOAD: DeviceRowSpec = {
  key: 'device.reload',
  group: 'device.app',
  label: 'Reload app',
  help: 'Fetches the app again; you stay paired',
}
const EXTERNAL_BROWSER: DeviceRowSpec = {
  key: 'device.external_browser',
  group: 'device.app',
  label: 'Open external links in',
  help: 'On iPhone and iPad Home Screen apps, open web links in this browser instead of the in-app overlay.',
}
const DETAILS: DeviceRowSpec = {
  key: 'device.live_details',
  group: 'device.live',
  label: 'Show Live details',
  help: 'How each command was heard, short transcripts that were no command, and why something was ignored.',
}

const MICS: { value: MicSource; label: string }[] = [
  { value: 'default', label: 'Default' },
  { value: 'phone', label: 'Phone microphone' },
  { value: 'bluetooth', label: 'Bluetooth / car microphone' },
]

/** This device's rows, in their groups' order. */
export const DEVICE_ROWS: DeviceRow[] = [
  {
    ...PUSH,
    Row: ({ scope }) => {
      const daemons = usePushDaemons()
      const support = pushSupport()
      const why = support !== 'ok' ? PUSH_OFF[support] : daemons.length ? undefined : 'Pair this device with a daemon first.'
      const { report, error } = useErrors(daemons)
      return (
        <SettingRow id={PUSH.key} label={PUSH.label} help={PUSH.help} scope={scope} disabled={why} error={error}>
          {why ? (
            <Switch checked={false} aria-label={PUSH.label} />
          ) : (
            <PerDaemon daemons={daemons} label={PUSH.label} Each={PushSwitch} report={report} />
          )}
        </SettingRow>
      )
    },
  },
  {
    ...PUSH_DONE,
    Row: ({ scope }) => {
      const daemons = usePushDaemons()
      const why = pushSupport() !== 'ok' || !daemons.length ? 'Needs notifications on.' : undefined
      const { report, error } = useErrors(daemons)
      return (
        <SettingRow id={PUSH_DONE.key} label={PUSH_DONE.label} help={PUSH_DONE.help} scope={scope} disabled={why} error={error}>
          {why ? (
            <Switch checked={false} aria-label={PUSH_DONE.label} />
          ) : (
            <PerDaemon daemons={daemons} label={PUSH_DONE.label} Each={DoneSwitch} report={report} />
          )}
        </SettingRow>
      )
    },
  },
  {
    ...THRESHOLD,
    Row: ({ scope }) => {
      const threshold = usePlanUsagePrefs((s) => s.threshold)
      const setThreshold = usePlanUsagePrefs((s) => s.setThreshold)
      // Nothing to highlight while the hub reads no plan (off, or a hub without it).
      if (!usePlanUsage().data?.enabled) return null
      // Beside the hub's switch it says "this device"; alone, its label does.
      const label = scope ? THRESHOLD.label : `${THRESHOLD.label} (this device)`
      return (
        <SettingRow id={THRESHOLD.key} label={label} help={THRESHOLD.help} scope={scope}>
          <Segmented
            aria-label={THRESHOLD.label}
            value={String(threshold)}
            options={THRESHOLDS.map((t) => ({ value: String(t), label: `${t}%` }))}
            onChange={(t) => setThreshold(Number(t))}
          />
        </SettingRow>
      )
    },
  },
  {
    ...WHEEL,
    Row: ({ scope }) => {
      const wheel = useChipSwitchPrefs((s) => s.wheel)
      const setWheel = useChipSwitchPrefs((s) => s.setWheel)
      return (
        <SettingRow id={WHEEL.key} label={WHEEL.label} help={WHEEL.help} scope={scope}>
          <Switch checked={wheel} onCheckedChange={setWheel} aria-label={WHEEL.label} />
        </SettingRow>
      )
    },
  },
  {
    ...SESSION_TABS,
    Row: ({ scope }) => {
      const enabled = useSessionTabs((s) => s.enabled)
      const setEnabled = useSessionTabs((s) => s.setEnabled)
      return (
        <SettingRow id={SESSION_TABS.key} label={SESSION_TABS.label} help={SESSION_TABS.help} scope={scope}>
          <Switch checked={enabled} onCheckedChange={setEnabled} aria-label={SESSION_TABS.label} />
        </SettingRow>
      )
    },
  },
  {
    ...MIC,
    Row: ({ scope }) => {
      const { mic, setMic } = useLiveAudio()
      return (
        <SettingRow id={MIC.key} label={MIC.label} help={MIC.help} scope={scope}>
          <Select aria-label={MIC.label} value={mic} onChange={(e) => setMic(e.target.value as MicSource)} className="w-48">
            {MICS.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </Select>
        </SettingRow>
      )
    },
  },
  {
    ...RELOAD,
    Row: ({ scope }) => {
      const size = useControlSize()
      const [state, setState] = useState<'idle' | 'busy' | 'failed'>('idle')
      const busy = state === 'busy'
      return (
        <SettingRow
          id={RELOAD.key}
          label={RELOAD.label}
          help={RELOAD.help}
          scope={scope}
          error={state === 'failed' ? 'Could not reload the app. Check your connection and try again.' : undefined}
        >
          <Button
            variant="outline"
            size={size}
            aria-label={RELOAD.label}
            disabled={busy}
            onClick={() => {
              setState('busy')
              void reloadApp().catch(() => setState('failed'))
            }}
          >
            {busy ? 'Reloading…' : 'Reload'}
          </Button>
        </SettingRow>
      )
    },
  },
  {
    ...EXTERNAL_BROWSER,
    Row: ({ scope }) => {
      const browser = useExternalLinkPrefs((s) => s.browser)
      const setBrowser = useExternalLinkPrefs((s) => s.setBrowser)
      return (
        <SettingRow id={EXTERNAL_BROWSER.key} label={EXTERNAL_BROWSER.label} help={EXTERNAL_BROWSER.help} scope={scope}>
          <Select
            aria-label={EXTERNAL_BROWSER.label}
            value={browser}
            onChange={(e) => setBrowser(e.target.value as ExternalBrowser)}
            className="w-48"
          >
            {EXTERNAL_BROWSERS.map((b) => (
              <option key={b.value} value={b.value}>
                {b.label}
              </option>
            ))}
          </Select>
        </SettingRow>
      )
    },
  },
  {
    ...DETAILS,
    Row: ({ scope }) => {
      const [details, setDetails] = useState(liveDetails)
      return (
        <SettingRow id={DETAILS.key} label={DETAILS.label} help={DETAILS.help} scope={scope}>
          <Switch
            checked={details}
            aria-label={DETAILS.label}
            onCheckedChange={(on) => {
              setDetails(on)
              setLiveDetails(on)
            }}
          />
        </SettingRow>
      )
    },
  },
]

export const DEVICE_SPECS: DeviceRowSpec[] = DEVICE_ROWS.map(({ Row: _, ...spec }) => spec)
export const deviceRow = (key: string) => DEVICE_ROWS.find((r) => r.key === key)
