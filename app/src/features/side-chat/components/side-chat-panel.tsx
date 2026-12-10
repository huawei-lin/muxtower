import { RotateCcw, X } from 'lucide-react'
import { FooterBar } from '@/components/ui/bar'
import { Button } from '@/components/ui/button'
import { PaneBody, PaneHeader } from '@/components/ui/pane'
import { SidePanel } from '@/components/ui/side-panel'
import type { AskSideChat } from '@/lib/api/types'
import {
  MAIN_MIN_WIDTH,
  SIDE_CHAT_WIDTH_MAX,
  SIDE_CHAT_WIDTH_MIN,
  sideChatOverlayWidthCss,
  sideChatWidthCss,
  useLayoutPrefs,
} from '@/lib/layout-prefs'
import { SIDEBAR_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useAskSideChat, useClearSideChat, useSideChat } from '../api/use-side-chat'
import { useSideChatStore } from '../store'
import { SideChatComposer } from './side-chat-composer'
import { SideChatMessages } from './side-chat-messages'

/** Side chat panel: docked beside the session on desktop (`SIDEBAR_QUERY`), right-edge drawer on smaller screens. */
export function SideChatPanel({
  daemonId,
  sessionId,
  sessionKey,
  enabled,
}: {
  daemonId: string
  sessionId: string
  sessionKey: string
  enabled: boolean
}) {
  const open = useSideChatStore((s) => Boolean(s.openByKey[sessionKey]))
  const quote = useSideChatStore((s) => s.quoteByKey[sessionKey] ?? null)
  const draft = useSideChatStore((s) => s.draftByKey[sessionKey] ?? '')
  const localPending = useSideChatStore((s) => s.pendingByKey[sessionKey]?.payload ?? null)
  const failed = useSideChatStore((s) => s.failedByKey[sessionKey] ?? null)
  const focusTick = useSideChatStore((s) => s.focusTick)
  const close = useSideChatStore((s) => s.close)
  const setQuote = useSideChatStore((s) => s.setQuote)
  const setDraft = useSideChatStore((s) => s.setDraft)
  const clearFailed = useSideChatStore((s) => s.clearFailed)
  const sideChatWidth = useLayoutPrefs((s) => s.sideChatWidth)
  const setSideChatWidth = useLayoutPrefs((s) => s.setSideChatWidth)
  const docked = useMediaQuery(SIDEBAR_QUERY)

  const thread = useSideChat(daemonId, sessionId, enabled && open, sessionKey)
  const ask = useAskSideChat(daemonId, sessionId, sessionKey)
  const clear = useClearSideChat(daemonId, sessionId, sessionKey)

  const messages = thread.data?.messages ?? []
  const pending = localPending ?? thread.data?.pending ?? null
  const busy = Boolean(pending) || clear.isPending

  const send = (question: string, attachedQuote: string | null = quote) => {
    if (busy) return
    const payload: AskSideChat = attachedQuote ? { question, quote: attachedQuote } : { question }
    clearFailed(sessionKey)
    setDraft(sessionKey, '')
    setQuote(sessionKey, null)
    ask.mutate(payload)
  }

  const error = failed?.error ?? clear.error?.message ?? thread.error?.message ?? null

  return (
    <SidePanel
      open={enabled && open}
      docked={docked}
      onOpenChange={(next) => !next && close(sessionKey)}
      label="Side chat"
      resize={{
        value: sideChatWidth,
        min: SIDE_CHAT_WIDTH_MIN,
        max: SIDE_CHAT_WIDTH_MAX,
        dockedCss: sideChatWidthCss,
        overlayCss: sideChatOverlayWidthCss,
        dockedMaxWidth: (panel) =>
          Math.min(
            SIDE_CHAT_WIDTH_MAX,
            Math.floor((panel.parentElement?.getBoundingClientRect().width ?? window.innerWidth) - MAIN_MIN_WIDTH),
          ),
        overlayMaxWidth: () => Math.min(SIDE_CHAT_WIDTH_MAX, Math.floor(window.innerWidth * 0.96)),
        onCommit: setSideChatWidth,
        onReset: () => setSideChatWidth(null),
      }}
    >
      <PaneHeader
        title="Side chat"
        subtitle="Ask alongside · read-only"
        actions={
          <>
            <Button
              variant="ghost"
              size="icon-sm"
              disabled={busy || messages.length === 0}
              aria-label="New side chat"
              title="Clear and start a new side chat"
              onClick={() => {
                clearFailed(sessionKey)
                clear.mutate()
              }}
            >
              <RotateCcw aria-hidden />
            </Button>
            <Button variant="ghost" size="icon-sm" aria-label="Close side chat" title="Close" onClick={() => close(sessionKey)}>
              <X aria-hidden />
            </Button>
          </>
        }
      />
      <PaneBody>
        <SideChatMessages
          messages={messages}
          pending={pending}
          error={error}
          onRetry={failed ? () => send(failed.payload.question, failed.payload.quote ?? null) : undefined}
        />
      </PaneBody>
      <FooterBar>
        <SideChatComposer
          quote={quote}
          draft={draft}
          busy={busy}
          focusTick={focusTick}
          onQuoteClear={() => setQuote(sessionKey, null)}
          onDraftChange={(value) => setDraft(sessionKey, value)}
          onSend={(question) => send(question)}
        />
      </FooterBar>
    </SidePanel>
  )
}
