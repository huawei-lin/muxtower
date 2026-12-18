import { ArrowUp, X } from 'lucide-react'
import { useEffect, useRef, type KeyboardEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/input'
import { ink, look } from '@/components/ui/intents'
import { TOUCH_QUERY, useMediaQuery } from '@/lib/use-media-query'

const QUICK_PROMPTS = [
  { label: 'Explain', prompt: 'Explain this clearly in the context of the session.' },
  { label: 'Summarize', prompt: 'Summarize the key points concisely.' },
  { label: 'Why?', prompt: 'Why is this happening, and what are the trade-offs?' },
] as const

/** Side chat input bar: removable quote card, quick prompt chips when a quote is attached, textarea + Send. */
export function SideChatComposer({
  quote,
  draft,
  busy,
  focusTick,
  onQuoteClear,
  onDraftChange,
  onSend,
}: {
  quote: string | null
  draft: string
  busy: boolean
  focusTick: number
  onQuoteClear: () => void
  onDraftChange: (value: string) => void
  onSend: (question: string) => void
}) {
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const touch = useMediaQuery(TOUCH_QUERY)

  useEffect(() => {
    inputRef.current?.focus()
  }, [focusTick])

  const submit = () => {
    const trimmed = draft.trim()
    if (!trimmed || busy) return
    onSend(trimmed)
  }

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing) return
    if (e.key === 'Enter' && !e.shiftKey && !touch) {
      e.preventDefault()
      submit()
    }
  }

  return (
    <div className="flex flex-col gap-2">
      {quote ? (
        <div className="flex flex-col gap-1.5">
          <div className={`${look.frame} flex items-start gap-2 px-2 py-1.5`}>
            <span aria-hidden className={`${look.quoteBar} mt-0.5 w-0.5 self-stretch shrink-0`} />
            <p className={`${ink.meta} line-clamp-3 min-w-0 flex-1 whitespace-pre-wrap break-words`}>{quote}</p>
            <Button variant="ghost" size="icon-xs" aria-label="Remove quote" title="Remove quote" onClick={onQuoteClear}>
              <X aria-hidden />
            </Button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {QUICK_PROMPTS.map((chip) => (
              <Button key={chip.label} size="xs" variant="outline" disabled={busy} onClick={() => onSend(chip.prompt)}>
                {chip.label}
              </Button>
            ))}
          </div>
        </div>
      ) : null}

      <div className="flex items-end gap-1.5">
        <Textarea
          ref={inputRef}
          rows={2}
          value={draft}
          disabled={busy}
          onChange={(e) => onDraftChange(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={quote ? 'Ask about the selected text…' : 'Ask a side question…'}
          aria-label="Side chat question"
          className="max-h-36 flex-1"
        />
        <Button size="icon" disabled={busy || !draft.trim()} aria-label="Send side chat message" title="Send" onClick={submit}>
          <ArrowUp aria-hidden />
        </Button>
      </div>
    </div>
  )
}
