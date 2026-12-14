import { Bot } from 'lucide-react'
import { MaskIcon } from '@/components/ui/mask-icon'
import { cn } from '@/lib/cn'
import { useRuntimeIcon } from '../api/use-runtime-icon'
import type { RuntimeMark } from '../model/facets'

/** Which agent a session is, as a small mark named for screen readers and on hover; `decorative` where
 *  its name is written beside it. The mark is its runtime's (`icon` in its TOML: `mark`), drawn in the text
 *  colour, never a color of its own: in this app color says what a session needs (its state), and an agent's
 *  color beside a state's would read as one. None, or not loaded: a generic robot (empty while it loads). */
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
  const icon = useRuntimeIcon(mark?.daemonId, mark?.id)
  const named = decorative ? { 'aria-hidden': true } : { role: 'img', 'aria-label': agent, title: agent }
  return (
    <span {...named} className={cn('inline-flex size-3.5 shrink-0', className)}>
      {icon.data ? (
        <MaskIcon url={icon.data} className="size-full" />
      ) : icon.isPending && mark ? null : (
        <Bot aria-hidden className="size-full" />
      )}
    </span>
  )
}
