import { Slot, Slottable } from '@radix-ui/react-slot'
import type { ReactElement, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { TOUCH_MIN_HEIGHT } from './button'
import { Chevron } from './indicators'
import { ink } from './intents'

/**
 * A row of a `SettingGroup` that opens a sub-page: its label, what is set there in a few words (`value`) and a
 * chevron; the label keeps its width, the value gives way. `link` is the router's `Link` to it, given no children (drawn as that link, as `HeaderButton` does).
 */
export function SettingLink({ label, value, link }: { label: string; value?: ReactNode; link: ReactElement }) {
  return (
    <Slot className={cn('flex w-full min-w-0 items-center gap-3 px-3 py-2 text-left', TOUCH_MIN_HEIGHT)}>
      <Slottable>{link}</Slottable>
      <span className={cn(ink.label, 'shrink-0 grow truncate')}>{label}</span>
      {value ? <span className={cn(ink.meta, 'min-w-0 truncate')}>{value}</span> : null}
      <Chevron open={false} quiet className="size-4 shrink-0" />
    </Slot>
  )
}
