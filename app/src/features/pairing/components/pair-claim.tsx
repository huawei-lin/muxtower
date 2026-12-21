import { CircleCheck, CircleX } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ink, look } from '@/components/ui/intents'
import { Label } from '@/components/ui/label'
import { pairAddress } from '@/lib/reach'
import { useClaim, type ClaimOutcome } from '../api/use-pairing'
import { guessDeviceName, type PairTarget } from '../pair-link'
import { PairEntry } from './pair-entry'

interface Row {
  target: PairTarget
  outcome?: ClaimOutcome
}

/** Only explicit submissions redeem codes. Completed rows stay out of subsequent batches. */
export function PairClaim({ targets, onDone }: { targets: PairTarget[]; onDone: () => void }) {
  const [deviceName, setDeviceName] = useState(guessDeviceName)
  const [rows, setRows] = useState<Row[]>(() => targets.map((target) => ({ target })))
  const [editing, setEditing] = useState<number>()
  const claim = useClaim()
  if (editing !== undefined) {
    return (
      <div className="flex w-full min-w-0 flex-col gap-2">
        <PairEntry
          initialUrl={rows[editing].target.url}
          onNext={(target) => {
            setRows(rows.map((row, i) => (i === editing ? { target } : row)))
            setEditing(undefined)
          }}
        />
        <Button variant="secondary" onClick={() => setEditing(undefined)}>
          Cancel
        </Button>
      </div>
    )
  }

  const ready = rows.filter(({ target, outcome }) => !outcome?.ok && target.code.trim() && !pairAddress(target.url, location).problem)
  const paired = rows.some((row) => row.outcome?.ok)
  return (
    <div className="flex w-full min-w-0 flex-col gap-3 text-left wrap-anywhere">
      <ul className="flex min-w-0 flex-col gap-2" aria-live="polite">
        {rows.map(({ target, outcome }, i) => {
          const { url, problem } = pairAddress(target.url, location)
          const error = problem ?? (!target.code.trim() ? 'Enter a pairing code.' : outcome?.message)
          return (
            <li key={i} className={`${look.frame} flex min-w-0 flex-col gap-2 px-3 py-2`}>
              {target.name && <p className={ink.strong}>{target.name}</p>}
              {url && <p className={ink.body}>{url}</p>}
              {outcome?.ok ? (
                <p className={`${ink.success} flex items-center gap-2`}>
                  <CircleCheck className="size-4" aria-hidden />
                  Paired
                </p>
              ) : (
                <>
                  {error && (
                    <p className={`${ink.danger} flex items-start gap-2`}>
                      <CircleX className="mt-0.5 size-4 shrink-0" aria-hidden />
                      {error}
                    </p>
                  )}
                  <Button size="sm" variant="secondary" className="self-start" disabled={claim.isPending} onClick={() => setEditing(i)}>
                    Edit address or code
                  </Button>
                </>
              )}
            </li>
          )
        })}
      </ul>
      {ready.length > 0 && (
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            if (claim.isPending) return
            claim.mutate(
              { targets: ready.map((row) => row.target), deviceName: deviceName.trim() || 'device' },
              {
                onSuccess(results) {
                  setRows(
                    rows.map((row) => {
                      const outcome = results[ready.indexOf(row)]
                      if (!outcome) return row
                      return { target: outcome.ok ? { ...row.target, code: '' } : row.target, outcome }
                    }),
                  )
                },
              },
            )
          }}
        >
          <Label>
            Name this device
            <Input value={deviceName} disabled={claim.isPending} onChange={(e) => setDeviceName(e.target.value)} maxLength={60} />
          </Label>
          <Button type="submit" disabled={claim.isPending}>
            {claim.isPending
              ? 'Pairing…'
              : ready.some((row) => row.outcome)
                ? 'Retry'
                : ready.length > 1
                  ? `Pair ${ready.length} daemons`
                  : 'Pair'}
          </Button>
        </form>
      )}
      {(paired || !ready.length) && (
        <Button disabled={claim.isPending} onClick={onDone}>
          {paired ? 'Continue' : 'Cancel'}
        </Button>
      )}
    </div>
  )
}
