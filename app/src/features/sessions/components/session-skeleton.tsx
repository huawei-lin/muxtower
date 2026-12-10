import { FooterBar } from '@/components/ui/bar'
import { Pane, PaneHeader } from '@/components/ui/pane'
import { Skeleton } from '@/components/ui/skeleton'

/** A session page while its session loads, in the page's own layout (the header with its name and state,
 *  the view, the message box in its place), so nothing moves when it comes. */
export function SessionSkeleton() {
  return (
    <Pane className="flex-1" aria-label="Loading the session">
      <PaneHeader
        title={
          <>
            <Skeleton shape="title" className="w-40 max-w-[50%]" />
            <Skeleton shape="badge" />
          </>
        }
        subtitle={<Skeleton className="w-72 max-w-full" />}
      />
      <div className="flex min-h-0 flex-1 flex-col justify-end gap-3 p-4">
        <Skeleton className="w-3/4" />
        <Skeleton className="w-1/2" />
        <Skeleton className="w-2/3" />
      </div>
      <FooterBar>
        {/* The composer in one row: its controls and a line of text (40 px with a finger, 34 with a mouse). */}
        <Skeleton shape="block" className="h-12 w-full pointer-coarse:h-[3.375rem]" />
      </FooterBar>
    </Pane>
  )
}
