import type { ComponentProps, InputHTMLAttributes, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { focusRing, text } from './styles'

const field = `w-full rounded-md border border-border bg-surface px-3 text-base text-fg placeholder:text-fg-muted ${focusRing} disabled:opacity-50 sm:text-sm`

/** A field. `icon`: a quiet icon at its start (a search field's magnifier), the text starting after it. */
export function Input({
  className,
  icon,
  compact = false,
  code,
  ...props
}: InputHTMLAttributes<HTMLInputElement> & {
  icon?: ReactNode
  /** smaller, quieter: a value shown for copying */
  compact?: boolean
  /** a code typed in, centred and spaced: `big` a page's one field (a short code), `digits` a few digits */
  code?: 'big' | 'digits'
}) {
  const input = (
    <input
      className={cn(
        field,
        'h-10',
        icon && 'pl-8',
        compact && 'h-8 text-xs text-fg-muted sm:text-xs',
        code && 'text-center font-mono tracking-widest',
        code === 'big' && 'h-12 text-xl uppercase sm:text-xl',
        code === 'digits' && 'text-lg tabular-nums sm:text-lg',
        className,
      )}
      {...props}
    />
  )
  if (!icon) return input
  return (
    <div className="relative">
      <span
        aria-hidden
        className={cn('pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 [&_svg]:size-4', text({ tone: 'muted' }))}
      >
        {icon}
      </span>
      {input}
    </div>
  )
}

/** A text area. `bare`: no box of its own, inside another that has it (the message box, a quote's reply).
 *  `code`: text kept as typed (monospace, its height the owner's to drag), e.g. Markdown. */
export function Textarea({
  className,
  bare = false,
  code = false,
  ...props
}: ComponentProps<'textarea'> & { bare?: boolean; code?: boolean }) {
  return (
    <textarea
      className={cn(
        field,
        'min-h-10 resize-none py-2',
        bare && 'rounded-none border-0 bg-transparent focus-visible:outline-none',
        code && 'resize-y font-mono text-sm leading-relaxed',
        className,
      )}
      {...props}
    />
  )
}
