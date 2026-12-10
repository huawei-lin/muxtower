import { Mic } from 'lucide-react'
import { ToolbarButton } from '@/components/ui/composer-toolbar'
import type { Dictation } from '../hooks/use-dictation'
import { keepFocus } from '@/components/ui/gesture'

/** Starts speaking a message. */
export function MicButton({ dictation }: { dictation: Dictation }) {
  return (
    <ToolbarButton
      aria-label="Speak"
      title="Speak: your words go into the message box"
      onPointerDown={keepFocus} // keep the phone keyboard as it is
      onClick={() => void dictation.start()}
    >
      <Mic />
    </ToolbarButton>
  )
}
