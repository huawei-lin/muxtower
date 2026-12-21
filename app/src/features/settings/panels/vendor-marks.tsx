import { Button } from '@/components/ui/button'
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
        <p className={ink.hint}>
          The hub downloads Lobe Icons from jsDelivr. Older hubs use niftybuttons.com. Logos belong to their owners.
        </p>
        {data.unavailable.length > 0 && <p className={ink.hint}>No logo available for {data.unavailable.join(', ')}.</p>}
        {data.enabled && Object.keys(data.logos).length === 0 && !change.isPending && !error && (
          <p className={ink.hint}>No logos downloaded yet. Agents keep their shapes until you download them.</p>
        )}
        {data.enabled && (
          <Button variant="secondary" size="sm" className="self-start" disabled={change.isPending} onClick={() => change.mutate(true)}>
            Download missing logos
          </Button>
        )}
        {change.isPending ? (
          <p role="status" className={ink.meta}>
            {change.variables ? 'Downloading logos…' : 'Removing logos…'}
          </p>
        ) : error ? (
          <p role="alert" className={ink.label}>
            {error}
          </p>
        ) : (
          change.isSuccess &&
          data.enabled && (
            <p role="status" className={ink.meta}>
              Logo check complete.
            </p>
          )
        )}
      </div>
    </div>
  )
}
