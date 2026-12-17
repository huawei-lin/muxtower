import { look } from '@/components/ui/intents'
import { Bot } from 'lucide-react'
import { MaskIcon } from '@/components/ui/mask-icon'
import { useVendorMarks } from '@/lib/daemons/use-vendor-marks'
import { cn } from '@/lib/cn'
import { useRuntimeIcon } from '../api/use-runtime-icon'
import type { RuntimeMark } from '../model/facets'

/** Which agent a session is, as a small mark named for screen readers and on hover; `decorative` where
 *  its name is written beside it. Single-colour shapes are tinted via CSS mask; colour vendor logos and
 *  multi-colour or brand-coloured custom SVGs render in their own colours via an inert `<img>`. None, or not
 *  loaded: a generic robot (empty while it loads). */
export function AgentMark({
  agent,
  mark,
  decorative,
  className,
}: {
  agent: string
  mark?: RuntimeMark | null
  decorative?: boolean
  className?: string
}) {
  const marks = useVendorMarks(mark?.runtime ? mark.daemonId : '')
  const logo = mark?.runtime ? marks.data?.logos[mark.runtime] : undefined
  const colour = logo && logo.shape === mark?.id ? logo.icon : undefined
  const icon = useRuntimeIcon(mark?.daemonId, colour ?? mark?.id)
  const named = decorative ? { 'aria-hidden': true } : { role: 'img', 'aria-label': agent, title: agent }
  return (
    <span {...named} className={cn('inline-flex size-3.5 shrink-0', className)}>
      {icon.data ? (
        colour ? (
          <img alt="" className={cn('size-full', look.vendorLogo)} src={icon.data.url} />
        ) : icon.data.colored ? (
          <img alt="" className="size-full object-contain" src={icon.data.url} />
        ) : (
          <MaskIcon url={icon.data.url} className="size-full" />
        )
      ) : icon.isPending && mark ? null : (
        <Bot aria-hidden className="size-full" />
      )}
    </span>
  )
}
