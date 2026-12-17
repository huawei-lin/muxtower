import { ink } from '@/components/ui/intents'
import { Segmented } from '@/components/ui/segmented'
import { SettingGroup } from '@/components/ui/setting-group'
import { SettingRow } from '@/components/ui/setting-row'
import { Switch } from '@/components/ui/switch'
import { LiveAudioNow } from '@/features/voice/components/live-audio-settings'
import { useLiveAudio, type CallAudioSetting, type NextTrack } from '@/features/voice/live/audio-prefs'

/** Settings › Voice › Live mode › In the car (this browser), for a phone on a car's Bluetooth: voice processing,
 *  read-aloud through the call audio, what a car's ⏭ does, and a line saying what is in use now. The microphone
 *  is a row of Live mode itself. */
export function Car() {
  const { processing, nextTrack, callAudio, setProcessing, setNextTrack, setCallAudio } = useLiveAudio()
  return (
    <div className="flex flex-col gap-4">
      <p className={ink.hint}>For a phone on a car's Bluetooth. Changes apply the next time Live starts.</p>
      <SettingGroup title="Audio">
        <SettingRow
          id="device.live_processing"
          label="Voice processing"
          help="Echo cancellation, noise suppression, auto gain. Off, the phone may stay on the car's media instead of a call, but more of the car's own sound is picked up (Read aloud never reaches the microphone: Live does not listen while it speaks)."
        >
          <Switch checked={processing} onCheckedChange={setProcessing} aria-label="Voice processing" />
        </SettingRow>
        <SettingRow
          id="device.live_call_audio"
          label="Read aloud through the call audio"
          help="On: the phone stays in hands-free mode during Live, and read-aloud plays on the call's route. Off: it plays as media, and the car's media buttons work. Auto: on for a phone or tablet."
        >
          <Segmented<CallAudioSetting>
            aria-label="Read aloud through the call audio"
            value={callAudio}
            options={[
              { value: 'auto', label: 'Auto' },
              { value: 'on', label: 'On' },
              { value: 'off', label: 'Off' },
            ]}
            onChange={setCallAudio}
          />
        </SettingRow>
        <SettingRow
          id="device.live_next_track"
          label="The car's ⏭ button"
          help="While Live and Read aloud are on, when read-aloud plays as media."
        >
          <Segmented<NextTrack>
            aria-label="The car's next button"
            value={nextTrack}
            options={[
              { value: 'read', label: 'Read all' },
              { value: 'send', label: 'Send' },
            ]}
            onChange={setNextTrack}
          />
        </SettingRow>
      </SettingGroup>
      <LiveAudioNow />
    </div>
  )
}
