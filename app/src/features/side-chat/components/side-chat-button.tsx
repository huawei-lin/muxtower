import { MessageSquarePlus } from 'lucide-react'
import { Button, ICON_BUTTON_SIZE, type ControlSize } from '@/components/ui/button'
import { CornerMark } from '@/components/ui/indicators'
import { useSideChat } from '../api/use-side-chat'
import { useSideChatStore } from '../store'

/** Session header button to open or hide the side chat panel, with a dot when history exists. */
export function SideChatButton({
  daemonId,
  sessionId,
  sessionKey,
  size,
}: {
  daemonId: string
  sessionId: string
  sessionKey: string
  size: ControlSize
}) {
  const open = useSideChatStore((s) => Boolean(s.openByKey[sessionKey]))
  const toggle = useSideChatStore((s) => s.toggle)
  const count = useSideChat(daemonId, sessionId, true).data?.messages.length ?? 0

  return (
    <span className="relative inline-flex">
      <Button
        variant={open ? 'secondary' : 'ghost'}
        size={ICON_BUTTON_SIZE[size]}
        className="relative"
        aria-label={open ? 'Hide side chat' : count > 0 ? 'Open side chat (has messages)' : 'Open side chat'}
        aria-pressed={open}
        title="Side chat"
        onClick={() => toggle(sessionKey)}
      >
        <MessageSquarePlus aria-hidden />
        <CornerMark alert={count > 0 && !open} tone="neutral" />
      </Button>
    </span>
  )
}
