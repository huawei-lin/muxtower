import { useState } from 'react'
import type { PairTarget } from '../pair-link'
import { PairClaim } from './pair-claim'
import { PairEntry } from './pair-entry'

export function PairCodeForm({ url }: { url: string }) {
  const [target, setTarget] = useState<PairTarget>()
  if (target) return <PairClaim targets={[target]} onDone={() => setTarget(undefined)} />
  return <PairEntry initialUrl={url} onNext={setTarget} />
}
