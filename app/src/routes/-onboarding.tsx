import { Link } from '@tanstack/react-router'
import { Server } from 'lucide-react'
import { EmptyState } from '@/components/ui/empty-state'
import { ink } from '@/components/ui/intents'
import { Loading } from '@/components/ui/skeleton'
import { PairCodeForm } from '@/features/pairing/components/pair-code-form'
import { WaitingPage } from '@/features/pairing/components/waiting-page'
import { usePairDestination } from '@/lib/runtime-config'

/** What the session list shows while this browser is paired with no daemon. */
export function Onboarding() {
  const { target, isPending } = usePairDestination()
  if (isPending) return <Loading />
  // At a daemon's own address: ask it to pair (a paired phone lets this browser in); where it takes no
  // requests, the code from `muxtower pair`.
  if (target) return <WaitingPage daemon={target} fallback={<PairWithCode target={target} />} />
  return (
    <div className="flex min-w-0 flex-1 justify-center overflow-y-auto p-4">
      <div className="h-fit w-full min-w-0 max-w-md wrap-anywhere md:my-auto">
        <EmptyState icon={<Server />} title="No daemons yet">
          Run <code className={ink.code}>muxtower pair</code> on the machine where your agents run, then{' '}
          <Link to="/settings/$category" params={{ category: 'device' }} className={ink.link}>
            add it here
          </Link>
          .
        </EmptyState>
      </div>
    </div>
  )
}

function PairWithCode({ target }: { target: { name: string; url: string } }) {
  return (
    <div className="flex min-w-0 flex-1 justify-center overflow-y-auto p-4">
      <div className="h-fit w-full min-w-0 max-w-md wrap-anywhere md:my-auto">
        <EmptyState icon={<Server />} title={`Pair this device with ${target.name}`}>
          <div className="flex flex-col items-center gap-3">
            <p>
              Run <code className={ink.code}>muxtower pair</code> on that machine and enter the code.
            </p>
            <PairCodeForm key={target.url} url={target.url} />
          </div>
        </EmptyState>
      </div>
    </div>
  )
}
