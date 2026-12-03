import { useState } from 'react'
import { Label } from '@/components/ui/label'
import { SuggestInput } from '@/components/ui/suggest-input'
import { useSessionEntries } from '../hooks/use-session-entries'
import { folderSuggestions } from '../model/counts'
import { expandHome, shortenHome } from '../model/facets'
import type { NewSessionPlace } from '../model/new-here'
import { NewSessionPlaces } from './new-session-places'

export function useNewSessionDirectory(initial: string, home: string | null) {
  const [cwd, setCwd] = useState(initial)
  const [edited, setEdited] = useState(false)
  const absolute = expandHome(cwd.trim(), home)
  const pick = (path: string) => {
    setCwd(path)
    setEdited(false)
  }
  return {
    cwd,
    absolute,
    display: edited ? cwd : shortenHome(cwd, home),
    pick,
    edit(path: string) {
      setCwd(path)
      setEdited(true)
    },
    preserve() {
      if (absolute !== cwd.trim()) pick(absolute)
    },
  }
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
  const { entries } = useSessionEntries()
  const shownFallback = shortenHome(fallback ?? '', home)
  const suggestions = folderSuggestions(entries, daemonId, node, home).flatMap(({ label, count }) => {
    const absolute = expandHome(label, home)
    return absolute === directory.absolute ? [] : [{ value: label, keywords: absolute, hint: `${count} session${count === 1 ? '' : 's'}` }]
  })
  return (
    <>
      {places && places.length > 1 ? <NewSessionPlaces places={places} cwd={directory.absolute} onPick={directory.pick} /> : null}
      <Label>
        Directory
        <SuggestInput
          required={!shownFallback}
          placeholder={shownFallback ? `Default: ${shownFallback}` : '~/code/project'}
          value={directory.display}
          onValueChange={directory.edit}
          suggestions={suggestions}
          code
        />
      </Label>
    </>
  )
}
