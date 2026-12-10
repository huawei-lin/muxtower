import { RotateCw } from 'lucide-react'
import { useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import type { Session } from '@/lib/api/types'
import { isSlashCommand } from '@/lib/slash-command'

/** The owner's last message, whose turn the agent ended with no reply (the daemon's `unanswered`): said so, over the
 *  message box, with Retry (`onRetry` sends it again, its text: pictures sent with it are not, which it says). Gone once
 *  tapped, and for good once the agent takes in another message. */
export function UnansweredNotice({ session, onRetry }: { session: Session; onRetry?: (text: string) => void }) {
  const asked = session.unanswered
  const key = asked ? `${asked.at ?? ''}|${asked.text}` : null
  const [retried, setRetried] = useState<string | null>(null)
  if (!asked || key === retried) return null
  // No Retry for a slash command (`/compact`): it asks the model nothing. For daemons before 0.1.273, which took
  // such a turn for unanswered; daemons since never do (`sessions/turn_end.py`). Can go once every daemon the app
  // may reach (a node updates with its hub; a daemon reached on its own may lag) is 0.1.273 or later.
  const retry = onRetry && asked.text && !isSlashCommand(asked.text) ? onRetry : undefined
  return (
    <Banner tone="warning" aligned data-unanswered>
      <span className="min-w-0 flex-1">
        No reply: the agent ended the turn without answering.
        {retry && asked.images ? ' Retry sends the text only; add the picture again.' : null}
      </span>
      {retry ? (
        <Button
          size="xs"
          variant="ghost"
          className="h-auto px-0"
          onClick={() => {
            setRetried(key)
            retry(asked.text)
          }}
        >
          <RotateCw aria-hidden /> Retry
        </Button>
      ) : null}
    </Banner>
  )
}
