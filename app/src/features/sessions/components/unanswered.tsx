import { RotateCw } from 'lucide-react'
import { useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import type { Session } from '@/lib/api/types'

/** The owner's last message, whose turn the agent ended with no reply (the daemon's `unanswered`): said so, over the
 *  message box, with Retry (`onRetry` sends it again, its text). Gone once tapped, and for good once the agent takes
 *  in another message. */
export function UnansweredNotice({ session, onRetry }: { session: Session; onRetry?: (text: string) => void }) {
  const asked = session.unanswered
  const key = asked ? `${asked.at ?? ''}|${asked.text}` : null
  const [retried, setRetried] = useState<string | null>(null)
  if (!asked || key === retried) return null
  return (
    <Banner tone="warning" aligned data-unanswered>
      <span className="min-w-0 flex-1">No reply: the agent ended the turn without answering.</span>
      {onRetry && asked.text ? (
        <Button
          size="xs"
          variant="ghost"
          className="h-auto px-0"
          onClick={() => {
            setRetried(key)
            onRetry(asked.text)
          }}
        >
          <RotateCw aria-hidden /> Retry
        </Button>
      ) : null}
    </Banner>
  )
}
