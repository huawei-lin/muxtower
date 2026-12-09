import { shortenHome, expandHome } from '@/lib/folder-paths'
import { Folder } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { ink } from '@/components/ui/intents'
import { Label } from '@/components/ui/label'
import { SuggestInput, type Suggestion } from '@/components/ui/suggest-input'
import { useFolders } from '../api/use-session-mutations'
import { useSessionEntries } from '../hooks/use-session-entries'
import { folderSuggestions } from '../model/counts'
import type { NewSessionPlace } from '../model/new-here'
import { NewSessionPlaces } from './new-session-places'

export function useNewSessionDirectory(initial: string, home: string | null) {
  const [value, setValue] = useState<string | null>(null)
  const cwd = value ?? shortenHome(initial, home)
  return { cwd, setCwd: setValue }
}

export function NewSessionDirectory({
  directory,
  daemonId,
  node,
  home,
  fallback,
  places,
}: {
  directory: ReturnType<typeof useNewSessionDirectory>
  daemonId: string
  node: string | null
  home: string | null
  fallback: string | null | undefined
  places?: NewSessionPlace[]
}) {
  const inputId = useId()
  const { entries } = useSessionEntries()
  const [focused, setFocused] = useState(false)
  const [debounced, setDebounced] = useState(directory.cwd)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(directory.cwd), 120)
    return () => clearTimeout(timer)
  }, [directory.cwd])

  const shownFallback = shortenHome(fallback ?? '', home)
  const absoluteCwd = expandHome(directory.cwd.trim(), home)
  const remoteFolders = useFolders(daemonId, node, debounced.trim(), focused)

  const seen = new Set<string>()
  const suggestions: Suggestion[] = []
  for (const { label, count } of folderSuggestions(entries, daemonId, node, home)) {
    const absolute = expandHome(label, home)
    if (absolute === absoluteCwd) continue
    seen.add(absolute)
    suggestions.push({ value: label, keywords: absolute, hint: `${count} session${count === 1 ? '' : 's'}` })
  }
  for (const absolute of remoteFolders.data ?? []) {
    if (absolute === absoluteCwd || seen.has(absolute)) continue
    seen.add(absolute)
    const label = shortenHome(absolute, home)
    suggestions.push({
      value: label,
      keywords: absolute,
      icon: <Folder aria-hidden className={`size-3.5 shrink-0 ${ink.quiet}`} />,
    })
  }

  return (
    <>
      {places && places.length > 1 ? (
        <NewSessionPlaces places={places} cwd={absoluteCwd} onPick={(path) => directory.setCwd(shortenHome(path, home))} />
      ) : null}
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={inputId}>Directory</Label>
        <SuggestInput
          id={inputId}
          required={!shownFallback}
          placeholder={shownFallback ? `Default: ${shownFallback}` : '~/code/project'}
          value={directory.cwd}
          onValueChange={directory.setCwd}
          suggestions={suggestions}
          maxShown={10}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          code
        />
      </div>
    </>
  )
}
