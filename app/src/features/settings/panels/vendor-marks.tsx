import { ink, look } from '@/components/ui/intents'
import { Switch } from '@/components/ui/switch'
import { useVendorMarks, useSetVendorMarks } from '@/lib/daemons/use-vendor-marks'

export function VendorMarksPanel({ daemonId }: { daemonId: string }) {
  const { data } = useVendorMarks(daemonId)
  const change = useSetVendorMarks(daemonId)
  if (!data) return null
  const error = change.isError ? 'Could not update vendor logos.' : data.error
  return (
    <div className={look.list}>
      <div className="flex flex-col gap-1 px-3 py-2">
        <label className="flex min-h-10 items-center justify-between gap-3">
          <span className={ink.label}>Use vendor logos</span>
          <Switch checked={data.enabled} disabled={change.isPending} onCheckedChange={(enabled) => change.mutate(enabled)} />
        </label>
        <p className={ink.hint}>Downloaded from Lobe Icons (cdn.jsdelivr.net), not part of muxtower. Logos belong to their owners.</p>
        {data.unavailable.length > 0 && <p className={ink.hint}>No logo available for {data.unavailable.join(', ')}.</p>}
        {change.isPending ? (
          <p role="status" className={ink.meta}>
            {change.variables ? 'Downloading logos…' : 'Removing logos…'}
          </p>
        ) : (
          error && (
            <p role="alert" className={ink.label}>
              {error}
            </p>
          )
        )}
      </div>
    </div>
  )
}
