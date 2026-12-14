import type { ComponentType } from 'react'
import { ink } from '@/components/ui/intents'
import { Segmented } from '@/components/ui/segmented'
import { Select } from '@/components/ui/select'
import { SettingRow, type SettingScope } from '@/components/ui/setting-row'
import { Switch } from '@/components/ui/switch'
import { pushSupport, usePushEnabled, useSetPushDone, useTogglePush } from '@/features/push/api/use-push'
import { THRESHOLDS, usePlanUsagePrefs } from '@/features/plan-usage/store'
import { useChipSwitchPrefs } from '@/features/sessions/store'
import { useLiveAudio, type MicSource } from '@/features/voice/live/audio-prefs'
import { liveDetails, setLiveDetails } from '@/features/voice/live/feedback'
import { useDaemonsStore } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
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

function PushSwitch({ daemon, label }: { daemon: Daemon; label: string }) {
  const enabled = usePushEnabled(daemon.id)
  const toggle = useTogglePush(daemon.id)
  return (
    <Switch
      checked={enabled.data ?? false}
      disabled={enabled.isPending || toggle.isPending}
      onCheckedChange={(on) => toggle.mutate(on)}
      aria-label={label}
    />
  )
}

function DoneSwitch({ daemon, label }: { daemon: Daemon; label: string }) {
  const enabled = usePushEnabled(daemon.id)
  const setDone = useSetPushDone(daemon.id)
  return (
    <Switch
      checked={daemon.pushDone ?? true}
      disabled={!enabled.data || setDone.isPending}
      onCheckedChange={(on) => setDone.mutate(on)}
      aria-label={label}
    />
  )
}

/** One switch per paired daemon, each named by it where there are several. */
function PerDaemon({ daemons, label, Each }: { daemons: Daemon[]; label: string; Each: typeof PushSwitch }) {
  if (daemons.length === 1) return <Each daemon={daemons[0]} label={label} />
  return (
    <span className="grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1">
      {daemons.map((d) => (
        <span key={d.id} className="contents">
          <span className={ink.meta}>{d.name}</span>
          <Each daemon={d} label={`${label}: ${d.name}`} />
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
const MIC: DeviceRowSpec = {
  key: 'device.live_mic',
  group: 'voice.live',
  label: 'Microphone',
  help: 'What Live listens with. Applies the next time Live starts.',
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
      return (
        <SettingRow id={PUSH.key} label={PUSH.label} help={PUSH.help} scope={scope} disabled={why}>
          {why ? <Switch checked={false} aria-label={PUSH.label} /> : <PerDaemon daemons={daemons} label={PUSH.label} Each={PushSwitch} />}
        </SettingRow>
      )
    },
  },
  {
    ...PUSH_DONE,
    Row: ({ scope }) => {
      const daemons = usePushDaemons()
      const why = pushSupport() !== 'ok' || !daemons.length ? 'Needs notifications on.' : undefined
      return (
        <SettingRow id={PUSH_DONE.key} label={PUSH_DONE.label} help={PUSH_DONE.help} scope={scope} disabled={why}>
          {why ? (
            <Switch checked={false} aria-label={PUSH_DONE.label} />
          ) : (
            <PerDaemon daemons={daemons} label={PUSH_DONE.label} Each={DoneSwitch} />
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
      return (
        <SettingRow id={THRESHOLD.key} label={THRESHOLD.label} help={THRESHOLD.help} scope={scope}>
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
