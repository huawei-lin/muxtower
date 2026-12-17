import { vendorLogo } from '@/components/ui/intents'
import { Bot } from 'lucide-react'
import { MaskIcon } from '@/components/ui/mask-icon'
import { useVendorMarks } from '@/lib/daemons/use-vendor-marks'
import { cn } from '@/lib/cn'
import { useRuntimeIcon } from '../api/use-runtime-icon'
import type { RuntimeMark } from '../model/facets'

/** A runtime's shape in the text colour, or the vendor logo for that exact runtime and shape.
 *  Only a row tile enlarges a loaded vendor logo. Compact marks keep their caller's size. */
export function AgentMark({
  agent,
  mark,
  decorative,
  tile,
  className,
}: {
  agent: string
  mark?: RuntimeMark | null
  decorative?: boolean
  tile?: boolean
  className?: string
}) {
  const marks = useVendorMarks(mark?.runtime ? mark.daemonId : '')
  const candidate = mark?.runtime && marks.data?.enabled ? marks.data.logos[mark.runtime] : undefined
  const logo = candidate && candidate.shape === mark?.id ? candidate : undefined
  const icon = useRuntimeIcon(mark?.daemonId, logo?.icon ?? mark?.id)
  const size = tile ? (logo && icon.data ? 'size-5.5' : 'size-4') : 'size-3.5'
  const named = decorative ? { 'aria-hidden': true } : { role: 'img', 'aria-label': agent, title: agent }
  return (
    <span {...named} className={cn('inline-flex shrink-0', size, className)}>
      {icon.data ? (
        logo && logo.presentation !== 'mask' ? (
          <img alt="" className={cn('size-full', vendorLogo({ legacy: logo.presentation !== 'color' }))} src={icon.data} />
        ) : (
          <MaskIcon url={icon.data} className="size-full" />
        )
      ) : icon.isPending && mark ? null : (
        <Bot aria-hidden className="size-full" />
      )}
    </span>
  )
}
