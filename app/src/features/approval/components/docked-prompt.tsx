import { CornerDownLeft, MessageSquare } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { NeedsYouLine, PromptSheet, PromptSheetBody } from '@/components/ui/prompt-sheet'
import { StatusIcon } from '@/components/ui/status-icon'
import { DIALOG_KIND, dialogReason, errorWords } from '@/lib/agent-state'
import type { PendingAction, Session } from '@/lib/api/types'
import { useControlSize } from '@/lib/use-control-size'
import { PROMPT_SHEET_ATTR } from '../hooks/use-pick-by-number'
import { PendingActionCard } from './pending-action-card'

/** What a prompt asks, in a few words, for its "Needs you" line (cut there, never wrapped). */
export function promptTitle(pending: PendingAction, agent?: string): string {
  if (pending.state === 'error') return errorWords(pending).title
  const questions = pending.questions ?? []
  if (questions.length > 1) return `${questions.length} questions`
  if (questions.length === 1) return questions[0]!.header || 'A question'
  if (pending.kind === 'peer_message') return `Message from ${pending.sender ?? 'another session'}`
  if (pending.kind === DIALOG_KIND) return dialogReason(agent)
  if (pending.takes_text) return pending.login ? 'A code to type' : 'An answer to type'
  return pending.tool_name ? `Allow ${pending.tool_name}?` : 'A choice to make'
}

/** The message box stays under it: its text is the answer (a code to type), or how to go on after a failed turn. */
export const keepsComposer = (pending: PendingAction) => !!pending.takes_text || pending.state === 'error'

/**
 * The prompt the agent waits on, docked where the message box is (the conversation view): a "Needs you" line
 * in the state's tone, then the prompt itself (`PendingActionCard`: numbered options, the digits 1–9 picking
 * them from the page), scrolling inside past half the pane. `onReply`: the message box instead, the prompt
 * put aside in one line (`AsideLine`); none where nothing can be written. A prompt that wants typed text
 * (`takes_text`), and a failed turn, keep the message box under them, so they offer no Reply.
 */
export function DockedPrompt({
  daemonId,
  session,
  pending,
  agent,
  onReply,
}: {
  daemonId: string
  session: Session
  pending: PendingAction
  agent?: string
  onReply?: () => void
}) {
  const size = useControlSize()
  return (
    <PromptSheet state={session.state} aria-label="Needs you" role="region" className="max-h-[50%]" {...{ [PROMPT_SHEET_ATTR]: '' }}>
      <NeedsYouLine
        state={session.state}
        icon={<StatusIcon state={session.state} />}
        trail={
          onReply && !keepsComposer(pending) ? (
            <Button variant="ghost" size={size} onClick={onReply}>
              <MessageSquare /> Reply
            </Button>
          ) : null
        }
      >
        {promptTitle(pending, agent)}
      </NeedsYouLine>
      <PromptSheetBody>
        <PendingActionCard daemonId={daemonId} sessionId={session.id} pending={pending} agent={agent} headed byNumber />
      </PromptSheetBody>
    </PromptSheet>
  )
}

/** The prompt put aside while the owner writes instead: its line alone, over the message box, with the way
 *  back to it. */
export function AsideLine({
  session,
  pending,
  agent,
  onBack,
}: {
  session: Session
  pending: PendingAction
  agent?: string
  onBack: () => void
}) {
  const size = useControlSize()
  return (
    <NeedsYouLine
      state={session.state}
      icon={<StatusIcon state={session.state} />}
      trail={
        <Button variant="ghost" size={size} onClick={onBack}>
          <CornerDownLeft /> Back to it
        </Button>
      }
    >
      {promptTitle(pending, agent)}
    </NeedsYouLine>
  )
}
