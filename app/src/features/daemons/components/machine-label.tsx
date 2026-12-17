import { Check, Pencil, X } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useLabelMachine } from '../api/use-nodes'
import { ink } from '@/components/ui/intents'

/** A machine's label, renamed in place: shown wherever the machine is, in place of its name, which stays its key
 *  (session ids, routing, config). Emptied (or its name again): the name is shown. */
export function MachineLabel({ daemonId, name, label }: { daemonId: string; name: string; label: string | null | undefined }) {
  const set = useLabelMachine(daemonId)
  const shown = label || name
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(shown)
  if (editing)
    return (
      <form
        className="flex items-center gap-1"
        onSubmit={(e) => {
          e.preventDefault()
          set.mutate({ name, label: draft.trim() || null }, { onSuccess: () => setEditing(false) })
        }}
      >
        <Input
          compact
          maxLength={40}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setEditing(false)
          }}
          aria-label={`Name ${name} is shown as`}
          autoFocus
        />
        <Button type="submit" variant="ghost" size="icon-sm" aria-label="Save the name" disabled={set.isPending}>
          <Check />
        </Button>
        <Button type="button" variant="ghost" size="icon-sm" aria-label="Cancel" onClick={() => setEditing(false)}>
          <X />
        </Button>
        {set.error ? <span className={ink.noteDanger}>{set.error.message}</span> : null}
      </form>
    )
  return (
    <span className={`${ink.body} flex items-center gap-1`}>
      <span className="min-w-0 truncate">{shown}</span>
      {label ? <span className={`${ink.meta} shrink-0`}>({name})</span> : null}
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label={`Rename ${shown}`}
        title="Rename"
        onClick={() => {
          setDraft(shown)
          setEditing(true)
        }}
      >
        <Pencil />
      </Button>
    </span>
  )
}
