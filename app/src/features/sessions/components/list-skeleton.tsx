import { listRow } from '@/components/ui/list-row'
import { listItem } from '@/components/ui/intents'
import { Skeleton } from '@/components/ui/skeleton'

const WIDTHS = ['w-2/3', 'w-1/2', 'w-3/4', 'w-2/5', 'w-3/5', 'w-1/2'] // names of different lengths

/** The session list before its first sessions come: rows in a row's shape (its avatar, then its three
 *  lines: the name, the role, what it said with its time), inside the list's own chrome. */
export function ListSkeleton({ rows = 6 }: { rows?: number }) {
  return (
    <div aria-hidden>
      {WIDTHS.slice(0, rows).map((width, i) => (
        <div key={i} className={`${listItem({})} ${listRow()}`}>
          <Skeleton shape="block" className="size-10 shrink-0" />
          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span className="flex h-5 items-center">
              <Skeleton shape="title" className={width} />
            </span>
            <span className="flex h-5 items-center">
              <Skeleton className="w-1/3" />
            </span>
            <span className="flex h-5 items-center gap-2">
              <Skeleton className="w-4/5" />
              <Skeleton className="ml-auto w-8 shrink-0" />
            </span>
          </div>
        </div>
      ))}
    </div>
  )
}
