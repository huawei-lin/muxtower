import { MessageSquareText } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { CopyButton } from '@/components/ui/copy-button'
import { EmptyState } from '@/components/ui/empty-state'
import { Spinner } from '@/components/ui/indicators'
import { bubble, ink, look } from '@/components/ui/intents'
import { Markdown } from '@/components/ui/markdown'
import type { AskSideChat, SideChatMessage } from '@/lib/api/types'

/** Scrollable side-chat conversation: user questions (with optional selected quote) and Markdown answers. */
export function SideChatMessages({
  messages,
  pending,
  error,
  onRetry,
  onExcerpt,
}: {
  messages: SideChatMessage[]
  pending: AskSideChat | null
  error: string | null
  onExcerpt?: () => void
  onRetry?: () => void
}) {
  const endRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: 'end' })
  }, [messages.length, pending, error])

  if (!messages.length && !pending && !error) {
    return (
      <div className="flex flex-1 items-center justify-center p-4">
        <EmptyState icon={<MessageSquareText />} title="Ask on the side">
          Each question is answered separately, from a fork of the latest main thread (or its recent messages, for an agent that cannot
          fork) and recent side chat history. Only the last 20 pairs are kept. Closing this panel lets a pending answer finish.
        </EmptyState>
      </div>
    )
  }

  return (
    <div className={`${ink.body} flex flex-col gap-3 p-3`} data-component="side-chat messages">
      {messages.map((msg) =>
        msg.role === 'user' ? (
          <div key={msg.id} className="flex flex-col items-end gap-1">
            {msg.quote ? <QuoteExcerpt text={msg.quote} /> : null}
            <div className={`${bubble({ state: 'prompt' })} max-w-[90%] break-words`}>{msg.content}</div>
          </div>
        ) : (
          <div key={msg.id} className="flex flex-col gap-1">
            <div className={`${look.panel} p-3`}>
              <Markdown>{msg.content}</Markdown>
            </div>
            <div className="flex items-center justify-end">
              <CopyButton text={msg.content} label="Copy reply" />
            </div>
          </div>
        ),
      )}

      {pending ? (
        <>
          <div className="flex flex-col items-end gap-1">
            {pending.quote ? <QuoteExcerpt text={pending.quote} /> : null}
            <div className={`${bubble({ state: 'pending' })} max-w-[90%] break-words`}>{pending.question}</div>
          </div>
          <div className="flex items-center gap-2 px-1 py-1" role="status" aria-live="polite">
            <Spinner />
            <span className={ink.meta}>Thinking…</span>
          </div>
        </>
      ) : null}

      {error ? (
        <Banner tone="error">
          <div className="flex flex-wrap items-center gap-2">
            <span className="w-full wrap-anywhere">{error}</span>
            {onExcerpt ? (
              <Button size="xs" variant="outline" onClick={onExcerpt}>
                Ask with recent excerpt instead
              </Button>
            ) : null}
            {onRetry ? (
              <Button size="xs" variant="outline" onClick={onRetry}>
                Retry
              </Button>
            ) : null}
          </div>
        </Banner>
      ) : null}

      <div ref={endRef} />
    </div>
  )
}

function QuoteExcerpt({ text }: { text: string }) {
  return (
    <div className={`${look.frame} flex max-w-[90%] gap-2 px-2 py-1.5`}>
      <span aria-hidden className={`${look.quoteBar} w-0.5 shrink-0`} />
      <p className={`${ink.meta} line-clamp-3 whitespace-pre-wrap break-words`}>{text}</p>
    </div>
  )
}
