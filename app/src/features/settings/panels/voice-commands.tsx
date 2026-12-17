import { Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import { ink } from '@/components/ui/intents'
import { SettingGroup } from '@/components/ui/setting-group'
import { SettingRow } from '@/components/ui/setting-row'
import { Switch } from '@/components/ui/switch'
import { chooseLanguages, chosenLanguages, PACK, packDownloaded, removePack, type Language } from '@/features/voice/live/kws'
import { PACKS } from '@/features/voice/live/packs'

// Each language's commands, as its pack says them.
const LANGUAGES = PACKS.map((p) => ({ id: p.id, label: p.name, words: Object.values(p.say).join(', ') }))

/** Settings › Voice › Live mode › Voice commands (this browser): a switch per language listened for (at least one
 *  stays on), and the model they need: its size, whether it is downloaded, and removing it. */
export function VoiceCommands() {
  const [languages, setLanguages] = useState(chosenLanguages)
  const [downloaded, setDownloaded] = useState<boolean | null>(null)
  useEffect(() => void packDownloaded().then(setDownloaded), [])
  const toggle = (id: Language, on: boolean) => {
    const next = on ? [...new Set([...languages, id])] : languages.filter((l) => l !== id)
    if (!next.length) return
    setLanguages(next)
    chooseLanguages(next)
  }
  return (
    <div className="flex flex-col gap-4">
      <p className={ink.hint}>
        Heard on this device, without uploading: say a command on its own. Changes apply the next time Live starts.
      </p>
      <SettingGroup title="Languages">
        {LANGUAGES.map((l) => {
          const on = languages.includes(l.id)
          const last = on && languages.length === 1
          return (
            <SettingRow
              key={l.id}
              id={`device.live_language.${l.id}`}
              label={l.label}
              help={l.words}
              disabled={last ? 'At least one stays on.' : undefined}
            >
              <Switch checked={on} onCheckedChange={(next) => toggle(l.id, next)} aria-label={l.label} />
            </SettingRow>
          )
        })}
      </SettingGroup>
      <SettingGroup title="Speech model">
        <SettingRow
          label={PACK.name}
          help={`${(PACK.bytes / 1e6).toFixed(1)} MB · ${downloaded === null ? '…' : downloaded ? 'downloaded' : 'downloaded when Live first starts'}`}
        >
          {downloaded ? (
            <Button variant="ghost" size="sm" onClick={() => void removePack().then(() => setDownloaded(false))}>
              <Trash2 /> Remove
            </Button>
          ) : (
            <span />
          )}
        </SettingRow>
      </SettingGroup>
    </div>
  )
}

/** The Voice commands row's summary: the languages on. */
export function useVoiceCommandsSummary(): string {
  const [languages] = useState(chosenLanguages)
  return LANGUAGES.filter((l) => languages.includes(l.id))
    .map((l) => l.label)
    .join(', ')
}
