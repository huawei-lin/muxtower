import { Square, Volume2 } from 'lucide-react'
import { Button, ICON_BUTTON_SIZE, type ControlSize } from '@/components/ui/button'
import { DropdownMenuItem } from '@/components/ui/dropdown-menu'
import { playSession, stopPlaying } from '../live/play'
import { useSpeech } from '../live/speech'
import { ReadAloudCaption } from './read-aloud-caption'

/** What Play reads: a session's latest reply, said by its name. */
interface ReadAloudOf {
  daemonId: string
  sessionId: string
  reply: string | null
  name: string
}

/** Play's one press, for the button and the menu item alike: whether this session's reply is being asked
 *  for or said, the press's name, and the press (stop it then, else read it). */
export function useReadAloud({ daemonId, sessionId, reply, name }: ReadAloudOf) {
  const key = `${daemonId}/${sessionId}`
  const reading = useSpeech((s) => s.asking === key || (s.speaking && s.front?.key === key))
  return {
    reading,
    label: reading ? 'Stop reading' : 'Read the last reply aloud',
    toggle: () => (reading ? stopPlaying() : reply ? void playSession({ daemonId, sessionId, name, reply }) : undefined),
  }
}

/**
 * Play, in a session's header, Live on or off: its latest reply's spoken summary, said in the hub's voice
 * (or the phone's), with the caption and the phone's media controls. The summary is made only on this
 * press (the hub keeps it per reply: a second press costs nothing). While it is asked for or said, the same
 * button stops it. Shown only once the session has a reply.
 */
export function PlayButton({ size = 'sm', ...props }: ReadAloudOf & { size?: ControlSize }) {
  const { reading, label, toggle } = useReadAloud(props)
  if (!props.reply) return null
  return (
    <Button
      variant="ghost"
      size={ICON_BUTTON_SIZE[size]}
      tone={reading ? 'accent' : undefined}
      aria-label={label}
      title={reading ? label : `${label}: a short spoken summary`}
      onClick={toggle}
    >
      {reading ? <Square /> : <Volume2 />}
    </Button>
  )
}

/** Play as an item of the session's menu (a phone's header, where the view switch and the menu have the
 *  room): the same press, named the same way. */
export function PlayMenuItem(props: ReadAloudOf) {
  const { reading, label, toggle } = useReadAloud(props)
  if (!props.reply) return null
  return (
    <DropdownMenuItem icon={reading ? Square : Volume2} onSelect={toggle}>
      {label}
    </DropdownMenuItem>
  )
}

/** Where what is read aloud shows: a line at the bottom of the session page, the caption floating above it
 *  (out of the flow: nothing moves). */
export function ReadAloudDock() {
  return (
    <div className="relative">
      <ReadAloudCaption />
    </div>
  )
}
