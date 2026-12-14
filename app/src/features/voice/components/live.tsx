import { AudioLines, BookOpenText, Ear, Pause, Play, Square, Volume2, VolumeX, X } from 'lucide-react'
import { useNavigate } from '@tanstack/react-router'
import { keysOf, matches, overlayOpen } from '@/lib/shortcuts'
import { SUMMARIES_SETTING, useSummariesOff } from '../api/use-summaries-off'
import { useEffect, useRef, useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { TOUCH_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { SEND_KEYS, isSendShortcut } from '@/lib/send-keys'
import { takeSuggestion } from '@/lib/suggestion-key'
import { cancelArmedSend, liveBusy, pauseLive, resumeLive, sendFromKey, stopLive, toggleLive, useLive, type Phase } from '../live/engine'
import { feedbackOf, liveDetails } from '../live/feedback'
import { readAll, stopSpeaking, useSpeech } from '../live/speech'
import { play } from '../live/play'
import { chooseHubVoice } from '../live/hub-voice'
import type { Command } from '../live/commands'
import { enabledPacks } from '../live/packs'
import { ChipButton, ToolbarButton, ToolbarChip, ToolbarSlot } from '@/components/ui/composer-toolbar'
import { useFirstUseTip } from '@/lib/use-first-use-tip'
import { LevelWave } from '@/components/ui/level-wave'
import { CrossFadeText } from '@/components/ui/cross-fade-text'
import { PRESENCE_MS } from '@/components/ui/presence'
import { useLingering } from '@/lib/use-lingering'
import type { WaveState } from '@/lib/wave-motion'
import { micLevel } from '../live/level'
import { ink, look } from '@/components/ui/intents'
import { keepFocus } from '@/components/ui/gesture'

const FEEDBACK_MS = 2000 // how long what became of the last thing heard stays in place of the hint
const SHORTCUT = keysOf('live')
const SEND = keysOf('liveSend') // ⌘↵ wherever focus is (`sendKey`)
/** Sends while Live is on, from anywhere on the page (`sendKey`). */
export { SEND_KEYS }

/** Live's own message box: the box itself, or a quote's reply inside it. */
const COMPOSER = 'textarea[aria-label="Message the agent"], textarea[data-quote]'

/** ⌘↵ (Ctrl+Enter off a Mac), never with Shift or Alt, sends while Live is on, wherever focus is: the
 *  message box, the conversation, the terminal, the session list, or nowhere in particular. Not in another
 *  field (a rename, a search, a new session's first message: its keys are that field's own), nor while a
 *  dialog or menu is open. */
export function sendKey(e: KeyboardEvent): boolean {
  if (!isSendShortcut(e)) return false
  if (overlayOpen({ drawers: false })) return false // the session list in its drawer is no dialog
  const at = document.activeElement
  // A text field other than Live's box keeps its own Enter; the terminal (keys of its own, but no field) does not.
  const field = at instanceof HTMLElement && (at.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(at.tagName))
  if (field && !at.matches(COMPOSER)) return false
  // Busy with what is said (heard, on its way, or just paused): ⌘↵ sends that (armed until it is written).
  // Idle, the box empty and a suggestion showing: ⌘↵ takes it, as with Live off.
  if (!liveBusy() && takeSuggestion()) return true
  return sendFromKey()
}

/** Turns Live on or off: hands-free speech into the message box. Alt+L does the same (and resumes it
 *  when paused). */
export function LiveButton() {
  const phase = useLive((s) => s.phase)
  const on = phase !== 'off' && phase !== 'error'
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!matches('live', e)) return
      e.preventDefault() // not the character Option+L types on a Mac
      if (useLive.getState().phase === 'paused') resumeLive()
      else void toggleLive()
    }
    // Before the message box's own keys (capture): with Live on, ⌘↵ there waits for speech still landing.
    const onSend = (e: KeyboardEvent) => {
      // Esc lets a ⌘↵ that waits for the speech go (nothing sent), unless a dialog takes Esc.
      if (e.key === 'Escape' && !overlayOpen() && cancelArmedSend()) {
        e.preventDefault()
        return
      }
      if (!sendKey(e)) return
      e.preventDefault()
      e.stopPropagation()
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener('keydown', onSend, true)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('keydown', onSend, true)
    }
  }, [])
  // On: the Live chip in the toolbar says so, and turns it off (`LiveChip`). The toggle shrinks away (and
  // comes back) instead of leaving a gap at once, so the controls beside it slide.
  return (
    <ToolbarSlot present={!on} icon>
      <ToolbarButton
        aria-label="Turn Live on"
        aria-pressed={false}
        title={`Live: speak hands-free into the message box (${SHORTCUT})`}
        onPointerDown={keepFocus} // keep the phone keyboard as it is
        onClick={() => void toggleLive()}
      >
        <AudioLines />
      </ToolbarButton>
    </ToolbarSlot>
  )
}

/** What Live is doing now, in words: `title` (what it does), `hint` (what to say), `feedback` (for a moment
 *  after something is heard, what became of it), `label` (the chip's few words). */
function useLiveStatus() {
  const { phase, speaking, pending, then, commands, heard } = useLive()
  const [, tick] = useState(0)
  useEffect(() => {
    if (!heard) return
    const timer = setTimeout(() => tick((n) => n + 1), FEEDBACK_MS)
    return () => clearTimeout(timer)
  }, [heard])
  const feedback = heard && Date.now() - heard.at < FEEDBACK_MS ? feedbackOf(heard.event, liveDetails()) : null
  const phone = useMediaQuery(TOUCH_QUERY)
  const mb = (bytes = 0) => (bytes / 1e6).toFixed(1)
  const status =
    commands.state === 'loading'
      ? commands.received
        ? `downloading voice commands, ${mb(commands.received)} of ${mb(commands.total)} MB (once)`
        : 'loading voice commands…'
      : commands.state === 'off' && commands.note
        ? `voice commands off: ${commands.note}`
        : null
  const paused = phase === 'paused'
  const hint = paused
    ? commands.state === 'ready'
      ? `say ${say('resume')} to write again`
      : 'tap to resume'
    : [
        phase === 'listening' ? `say ${say('send')}${phone ? '' : ` or ${SEND}`} to send, ${say('pause')} to stop writing` : null,
        status ?? (commands.state === 'ready' && phase === 'listening' ? 'commands on device' : null),
      ]
        .filter(Boolean)
        .join(' · ')
  const title = paused
    ? commands.state === 'ready'
      ? 'Commands only'
      : 'Paused'
    : phase === 'starting'
      ? 'Starting Live…'
      : speaking
        ? `Live · hearing you…${then === 'send' ? ' then sending' : ''}`
        : pending
          ? `Live · writing…${pending > 1 ? ` (${pending})` : ''}${then === 'send' ? ' then sending' : ''}`
          : 'Live · speak to write'
  const label =
    feedback ??
    (paused
      ? title
      : phase === 'starting'
        ? 'Starting…'
        : commands.state === 'loading'
          ? 'Live · loading…'
          : then === 'send' && (speaking || pending)
            ? 'Live · sending…'
            : 'Live')
  // Where the pill has no room for the whole label (a narrow phone, measured: `CrossFadeText`), its first word.
  const shortLabel = !feedback && paused && commands.state === 'ready' ? 'Commands' : undefined
  return { phase, paused, speaking, commands, title, hint, feedback, label, shortLabel }
}

/** A command as its words in the languages chosen ("send", or one per language, joined by " / "). */
const say = (command: Command) =>
  enabledPacks()
    .map((p) => p.say[command])
    .join(' / ')

/** Whether Live's chip is in the toolbar: while Live is on, and for as long after as it takes to fade out. */
export const useLiveChipShown = (on: boolean) => useLingering(on, PRESENCE_MS)

/** Read aloud's place in the chip while summaries are off on the hub: it would have nothing to say, so one tap
 *  goes to where they turn on (Settings › Voice, landing on the switch). */
function SummariesOffButton() {
  const navigate = useNavigate()
  return (
    <ChipButton
      icon
      aria-label="Read aloud needs summaries: turn them on in Settings"
      title="Read aloud needs summaries, off on the hub: turn them on in Settings › Voice"
      onPointerDown={keepFocus}
      onClick={() => void navigate({ to: '/settings/$category', params: { category: 'voice' }, search: { focus: SUMMARIES_SETTING } })}
    >
      <VolumeX />
    </ChipButton>
  )
}

/** The wave's state: flat in the idle tone while starting, paused, leaving, or while Read aloud speaks (the
 *  microphone is not listened to then); else the microphone's level, in the accent once speech is heard. */
export function waveState(phase: Phase, speaking: boolean, readingAloud: boolean): WaveState {
  if (phase !== 'listening' || readingAloud) return 'idle'
  return speaking ? 'hearing' : 'listening'
}

/** Live in the composer's toolbar, while it is on: "∿ Live", a small wave drawn by the microphone's level
 *  (flat when quiet; rippling as high as what it hears, before the VAD calls it speech too, so a wrong or muted
 *  microphone stays flat; in the accent once it hears you; `LevelWave`), and for a moment after something is
 *  heard, what became of it ("✓ sent", cross-faded), with Read aloud (mute) and pause inside it. Paused
 *  (commands only): muted, an ear over the flattened wave, and resume in pause's place. It fades in and out,
 *  and its width eases to what it holds (`ToolbarChip`). The words to say are in its tooltip and, once, in a
 *  tip over the box (`LiveBar`). Its label turns Live off, as Alt+L does. */
export function LiveChip() {
  const live = useLiveStatus()
  const readAloud = useSpeech((s) => s.readAloud)
  const setReadAloud = useSpeech((s) => s.setReadAloud)
  const summariesOff = useSummariesOff(useSpeech((s) => s.front?.daemonId))
  const talking = useSpeech((s) => s.speaking)
  // Leaving (Live off), it fades out as it last was.
  const last = useRef(live)
  const leaving = live.phase === 'off' || live.phase === 'error'
  if (!leaving) last.current = live
  const { phase, paused, speaking, commands, title, hint, feedback, label, shortLabel } = leaving ? last.current : live
  // Live just turned on (it starts first): the chip comes in. A page opened with Live on shows it at once.
  const [appear] = useState(live.phase === 'starting')
  if (leaving && last.current.phase === 'off') return null // never on here: nothing to fade out
  const words = `${title}${hint ? ` · ${hint}` : ''}`
  return (
    <ToolbarChip tone={paused ? 'muted' : 'accent'} present={!leaving} appear={appear} data-component="live chip">
      {/* What it is doing, said to a screen reader as it changes (the chip shows it short). */}
      <span role="status" aria-live="polite" className="sr-only">
        {title}
        {feedback ?? (hint ? `· ${hint}` : '')}
      </span>
      <ChipButton
        aria-pressed
        aria-label={paused ? 'Live: commands only. Turn Live off' : 'Live: writing. Turn Live off'}
        title={`${words}\n${paused ? `${SHORTCUT} writes again` : `${SHORTCUT} turns it off`}; tap to turn Live off`}
        onPointerDown={keepFocus}
        onClick={() => void stopLive()}
      >
        <LevelWave
          source={micLevel}
          state={leaving ? 'idle' : waveState(phase, speaking, talking)}
          covered={paused}
          cover={commands.state === 'ready' ? <Ear /> : <Pause />}
        />
        <CrossFadeText text={label} short={shortLabel} strong={!!feedback} />
      </ChipButton>
      {phase === 'listening' || paused ? (
        <>
          {summariesOff && !readAloud ? (
            <SummariesOffButton />
          ) : (
            <ChipButton
              icon
              aria-pressed={readAloud}
              aria-label={readAloud ? 'Read aloud: on. Turn it off' : 'Read aloud: say each turn of this session when it ends'}
              title={
                readAloud ? 'Read aloud: on (停 / stop, 再说一遍 / say again, 读全文 / read all)' : 'Read aloud each turn when it ends'
              }
              onPointerDown={keepFocus}
              onClick={() => setReadAloud(!readAloud)}
            >
              {readAloud ? <Volume2 /> : <VolumeX />}
            </ChipButton>
          )}
          {paused ? (
            <ChipButton
              icon
              aria-label={commands.state === 'ready' ? 'Write again' : 'Resume'}
              title={commands.state === 'ready' ? `Write again (or say ${say('resume')})` : 'Resume'}
              onPointerDown={keepFocus}
              onClick={resumeLive}
            >
              <Play />
            </ChipButton>
          ) : (
            <ChipButton
              icon
              aria-label="Stop writing (commands only)"
              title="Stop writing: only commands are heard until you resume"
              onPointerDown={keepFocus}
              onClick={pauseLive}
            >
              <Pause />
            </ChipButton>
          )}
        </>
      ) : null}
    </ToolbarChip>
  )
}

/** What Live adds over the message box, apart from its chip (`LiveChip`): its error; once, the first time it
 *  is on, a tip with the words to say (on a phone also that it needs the page in front and the screen on);
 *  and with Read aloud on, its controls, big enough to hit without looking long. */
export function LiveBar({
  daemonId = '',
  sessionId = '',
  reply = null,
  name = '',
}: {
  daemonId?: string
  sessionId?: string
  /** The session's latest reply: Play and Read all have something to say. */
  reply?: string | null
  /** The session's name: whose words the caption and the phone's media controls show. */
  name?: string
}) {
  const { phase, error } = useLive()
  const readAloud = useSpeech((s) => s.readAloud)
  const talking = useSpeech((s) => s.speaking)
  const key = `${daemonId}/${sessionId}`
  const isNew = useSpeech((s) => Boolean(s.unheard[key]))
  const voiceNote = useSpeech((s) => s.note)
  // Whose voice: the hub's (its daemon's, when it has one), else the phone's.
  useEffect(() => {
    if (readAloud) void chooseHubVoice(daemonId || null)
  }, [readAloud, daemonId])
  // The session in front and its latest reply: what Play and Read all are about.
  useEffect(() => {
    useSpeech.setState({ front: { key, daemonId, sessionId, name, reply: reply ?? null } })
    return () => {
      useSpeech.setState({ front: null })
    }
  }, [key, reply, daemonId, sessionId, name])
  const big = readAloud && phase !== 'starting'
  const phone = useMediaQuery(TOUCH_QUERY)
  const [tip, dismiss] = useFirstUseTip('live')
  useEffect(() => () => void (useLive.getState().phase === 'error' && stopLive()), [])
  if (phase === 'off') return null
  if (phase === 'error')
    return error ? (
      <Banner tone="error" aligned>
        {error}
      </Banner>
    ) : null
  return (
    <>
      {tip ? (
        <Banner
          tone="info"
          aligned
          action={
            <Button variant="ghost" size="icon-sm" aria-label="Got it" onClick={dismiss}>
              <X />
            </Button>
          }
        >
          <span className="min-w-0 flex-1">
            Live: say {say('send')}
            {phone ? '' : ` or press ${SEND}`} to send, {say('pause')} to stop writing.
            {phone ? ' It works only with this page in front and the screen on.' : ''}
          </span>
        </Banner>
      ) : null}
      {/* The caption floats above the footer (`ReadAloudDock`, the session page's). */}
      {big ? (
        // Read aloud: what it can do, big enough to hit without looking long.
        <div className="flex flex-wrap gap-2 px-2 pb-1" role="group" aria-label="Read aloud">
          {voiceNote ? <p className={`${ink.meta} w-full`}>{voiceNote}</p> : null}
          <Button
            variant="secondary"
            size="lg"
            className="flex-1"
            disabled={!reply}
            onClick={() => void play({ daemonId, sessionId })}
            onPointerDown={keepFocus}
          >
            <Play /> Play{isNew ? <span className={look.tag}>new</span> : null}
          </Button>
          <Button variant="secondary" size="lg" className="flex-1" disabled={!reply} onClick={readAll} onPointerDown={keepFocus}>
            <BookOpenText /> Read all
          </Button>
          <Button variant="secondary" size="lg" className="flex-1" disabled={!talking} onClick={stopSpeaking} onPointerDown={keepFocus}>
            <Square /> Stop
          </Button>
        </div>
      ) : null}
    </>
  )
}
