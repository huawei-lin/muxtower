import { Plus, X } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState, type ComponentProps, type KeyboardEvent, type ReactNode } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/input'
import { cn } from '@/lib/cn'
import { onFontsLoaded } from '@/lib/fonts'
import { PHONE_QUERY, TOUCH_QUERY, useMediaQuery } from '@/lib/use-media-query'
import type { Track } from '@/lib/use-outbox'
import { MAC, SEND_KEYS } from '@/lib/send-keys'
import { setSuggestionTaker } from '@/lib/suggestion-key'
import { useAcceptSuggestion, useSendInput } from '../api/use-terminal'
import { takeAttachments, useAttachments } from '../hooks/use-attachments'
import { useFiles } from '../hooks/use-files'
import { useComposerPanel, usePanelSwipe } from '../hooks/use-composer-panel'
import { useGuardedKeys } from '../hooks/use-guarded-keys'
import { useComposerKeys } from '../hooks/use-composer-keys'
import { imagesIn } from '../images'
import { withQuotes, type Quote } from '../quotes'
import { draftKey as keyOf, useDrafts } from '../store'
import { ImageCards } from './image-cards'
import { AttachmentRow, FileCards } from './file-cards'
import { AttachPickers, PanelAttach, PhotoButton, SendButton, attachChoices, type AttachRefs } from './composer-controls'
import { KeyPad, PAD_KEYS } from './key-pad'
import { matches, PROMPT_ARM_MS, PROMPT_DIGITS } from '@/lib/shortcuts'
import { QuoteCards } from './quote-cards'
import { submitters } from '../draft-box'
import { useTokenMenu, type TokenSource } from '@/components/ui/token-menu'
import { composerField, composerNoteLine, composerText, composerTop } from '@/components/ui/composer-field'
import { ComposerSize, ToolbarButton, ToolbarGroup } from '@/components/ui/composer-toolbar'
import { useControlSize } from '@/lib/use-control-size'
import { linesOf, nextRows, type RowState } from '../composer-rows'
import { look } from '@/components/ui/intents'
import { Fold } from '@/components/ui/fold'
import { keepFocus } from '@/components/ui/gesture'
import { useAttachPickers } from '@/lib/attach-picker'

/** Send outside the component so the pending promise never holds the render's files or previews.
 * Per-call mutation callbacks are lost on navigation, but the promise still settles. */
async function submitAttached(
  key: string,
  { text, quotes, message }: { text: string; quotes: Quote[]; message: string },
  send: ReturnType<typeof useSendInput>['mutateAsync'],
  track?: Track,
) {
  const taken = takeAttachments(key)
  if (!taken) return
  const { setDraft, setQuotes } = useDrafts.getState()
  setDraft(key, '')
  setQuotes(key, [])
  const tracked = track?.(message, taken.summary)
  try {
    const encoded = await taken.encode()
    if (!encoded || !taken.valid()) {
      tracked?.failed(new Error('Could not read that picture.'))
      return
    }
    const result = await send({ text: message, enter: true, ...encoded })
    tracked?.sent(result)
    taken.finish(true)
  } catch (error) {
    if (tracked) {
      tracked.failed(error instanceof Error ? error : new Error('Could not send that message.'))
      taken.finish(true)
      return
    }
    if (!taken.valid()) return
    const now = useDrafts.getState()
    setDraft(key, [text, now.drafts[key] ?? ''].filter(Boolean).join('\n'))
    setQuotes(key, [...quotes, ...(now.quotes[key] ?? [])])
    taken.finish(false)
  }
}

const NO_QUOTES: Quote[] = []
/** While the key pad shows and the box is empty, a computer's keys that drive its keys (`padKeyOf`). Not
 *  ^C and ^U: a browser's and a Mac's copy and editing keys. */
const PAD_OF: Record<string, string> = {
  ArrowUp: 'Up',
  ArrowDown: 'Down',
  ArrowLeft: 'Left',
  ArrowRight: 'Right',
  Enter: 'Enter',
  Escape: 'Escape',
}
const REPEATS = new Set(['Up', 'Down', 'Left', 'Right'])
const DIGITS = new Set<string>(PROMPT_DIGITS)
const DRIVES = 'Keyboard drives these keys while the box is empty'

/** The pad key a key press stands for, or none: one of `PAD_OF` alone, or Shift+Tab. */
export function padKeyOf(e: { key: string; shiftKey: boolean; ctrlKey: boolean; metaKey: boolean; altKey: boolean }) {
  if (e.ctrlKey || e.metaKey || e.altKey) return undefined
  if (e.key === 'Tab') return e.shiftKey ? 'BTab' : undefined
  return e.shiftKey ? undefined : PAD_OF[e.key]
}

/** One row: the keys toggle, the message textarea (sent followed by Enter) and Send. The keys a phone
 *  keyboard lacks open above it, and stay open or closed as last left. What the message quotes (text
 *  selected and replied to) waits above the textarea, apart from what is typed, each with its own remove and
 *  reply (`QuoteCards`), and goes first in the message (`withQuotes`). What is typed and quoted is kept
 *  per session until it is sent (`useDrafts`). With `track` (a session whose conversation is shown), a
 *  message leaves the textarea at once and waits at the end of the conversation (`useOutgoing`); if it
 *  cannot be sent, it stays there, said not sent, with Retry. `note`: one quiet line above the row, said
 *  of every message here (where they wait). Enter sends with a keyboard; on a phone, return is a new line and Send sends, so
 *  the keyboard can be put away and more quoted first. `keys`: the key names this session accepts; empty
 *  means all of them. `images`: the session takes pictures with a message (pasted, dropped or picked;
 *  `useAttachments`), shown above the words. Any other file (every file, where it takes no pictures) is
 *  uploaded as it is added and goes with the message by id (`useFiles`); Send waits for uploads on their way. Other features add to it: `extra` beside Send (the microphone), and `cover`, shown
 *  instead of the row while it is there (speaking). */
export function InputBar(props: ComponentProps<typeof Composer>) {
  // A pending Send and its mutation observer belong only to the box that requested it.
  return <Composer key={JSON.stringify([props.daemonId, props.sessionId, props.textDialog?.rule])} {...props} />
}

function Composer({
  daemonId,
  sessionId,
  keys = [],
  images = false,
  track,
  textDialog,
  extra,
  cover,
  mention,
  commands,
  guard,
  suggestion,
  keySends = true,
  note,
  noteAction,
  chips,
  above,
  promptKeys,
  promptDigits = false,
}: {
  daemonId: string
  sessionId: string
  keys?: string[]
  images?: boolean
  track?: Track
  textDialog?: { rule: string; login: boolean }
  extra?: ReactNode
  cover?: ReactNode
  /** What `@` offers to mention, in the textarea and in each quote's reply (from another feature, as a slot). */
  mention?: TokenSource
  /** What `/` offers at the start of the empty box: slash commands sent before (a pick inserts, never sends). */
  commands?: TokenSource
  /** Why a key of the pad should ask before it goes (a second tap sends it), or null: `useGuardedKeys`. */
  guard?: (key: string) => string | null
  /** The prompt the agent suggests while it waits at its prompt: Send on the empty box sends it, and ⌘↵
   *  too unless `keySends` is false (Live on: there ⌘↵ sends what is being said). */
  suggestion?: string | null
  keySends?: boolean
  note?: string | null
  /** What can be done about the note: a link after it (e.g. Continue in terminal). */
  noteAction?: ReactNode
  /** Chips of the toolbar, after + and photos (Live while on, Send now while a message is queued). */
  chips?: ReactNode
  /** Notices over the box, with its own (a tip shown once). */
  above?: ReactNode
  /** A prompt of the agent's waits, answered in its terminal (the terminal view in front): which one (its
   *  request, or any word that changes with it). The key pad opens once for each (closing it stays closed),
   *  and, with `promptDigits`, a computer's keyboard sends the digits 1–9 from the empty box as keys
   *  (`padDigits`). */
  promptKeys?: string | null
  /** With `promptKeys`: its agent's dialogs pick an option by its number (`capabilities.digits_pick`), so the
   *  digits go as keys, once the prompt has shown `PROMPT_ARM_MS`. Without it, digits are text as always. */
  promptDigits?: boolean
}) {
  const send = useSendInput(daemonId, sessionId)
  // A message the conversation shows on its way (`track`): its failure is said there, not in a banner.
  const sendTracked = useSendInput(daemonId, sessionId)
  const accept = useAcceptSuggestion(daemonId, sessionId)
  const draftKey = keyOf(daemonId, sessionId)
  const savedDraft = useDrafts((s) => s.drafts[draftKey] ?? '')
  const [dialogDraft, setDialogDraft] = useState('')
  const draft = textDialog ? dialogDraft : savedDraft
  const setDraft = useDrafts((s) => s.setDraft)
  const setText = (value: string) => (textDialog ? setDialogDraft(value) : setDraft(draftKey, value))
  const savedQuotes = useDrafts((s) => s.quotes[draftKey])
  const quotes = textDialog ? NO_QUOTES : (savedQuotes ?? NO_QUOTES)
  const setQuotes = useDrafts((s) => s.setQuotes)
  const message = withQuotes(quotes, draft)
  const touch = useMediaQuery(TOUCH_QUERY) // a phone: its keyboard covers half the screen, its return key is a new line
  const pictures = useAttachments(draftKey, !textDialog)
  const files = useFiles(daemonId, sessionId, !textDialog)
  /** Files added (picked, pasted, dropped): pictures as pictures where the session takes them, the rest
   *  uploaded. */
  const attach = (list: FileList | File[] | null | undefined) => {
    if (textDialog) return
    const all = Array.from(list ?? [])
    const shown = images ? imagesIn(all) : []
    if (shown.length) void pictures.add(shown)
    files.add(all.filter((f) => !shown.includes(f)))
  }
  const attached = pictures.items.length + files.ready
  const textarea = useRef<HTMLTextAreaElement>(null)
  const lastReply = useDrafts((s) => s.quoted[draftKey])
  // Replies made since this textarea showed (not one from before, coming back to the session): its card
  // opens, its own reply focused (`QuoteCards`).
  const shownAt = useRef(lastReply?.n ?? 0)
  const replied = lastReply && lastReply.n > shownAt.current ? lastReply : undefined
  // Only quotes, nothing written: a first Enter does not send them, it goes on to the line to write
  // (`armed`); a second one sends them as they are. Writing anything, or quoting more, starts over.
  const quoteOnly =
    quotes.length > 0 && !draft.trim() && quotes.every((q) => !q.reply.trim()) && !pictures.items.length && !files.items.length
  const [armed, setArmed] = useState(false)
  useEffect(() => setArmed(false), [message])
  const filled = useDrafts((s) => s.filled[draftKey] ?? 0)
  const seenFill = useRef(filled)
  useEffect(() => {
    // Filled in from outside (a code block as a command): there to read and send, from its end.
    if (filled === seenFill.current) return
    seenFill.current = filled
    const el = textarea.current
    el?.focus()
    el?.setSelectionRange(el.value.length, el.value.length)
  }, [filled])
  // The + panel (keys; pictures on a phone): this session's while its page shows, never kept; a swipe up
  // on the composer opens it, down closes it (touch).
  const [open, setOpen] = useComposerPanel(draftKey)
  const [padFor, setPadFor] = useState<string | null>(null)
  const digitsFrom = useRef(Infinity) // when the digits start going as keys for this prompt
  useEffect(() => {
    digitsFrom.current = promptKeys ? performance.now() + PROMPT_ARM_MS : Infinity
  }, [promptKeys])
  if (promptKeys && promptKeys !== padFor) {
    setPadFor(promptKeys) // once per prompt, while rendering (no effect): the pad shows with the prompt's first paint
    if (!open) setOpen(true)
  }
  const composer = useRef<HTMLDivElement>(null)
  usePanelSwipe(composer, open, setOpen)
  const narrow = useMediaQuery(PHONE_QUERY) // a phone's toolbar: Uploading… as its spinner alone
  const size = useControlSize()
  const choices = attachChoices({ touch, images: images && !textDialog })
  const guarded = useGuardedKeys(guard ?? (() => null), (key) => send.mutate({ key }))
  const guardedKeys = guard ? PAD_KEYS.filter((k) => guard(k)) : []
  const picker = useRef<HTMLInputElement>(null) // any file (also ⌘K's)
  const photoPicker = useRef<HTMLInputElement>(null) // the photo library
  const cameraPicker = useRef<HTMLInputElement>(null)
  const pickers: AttachRefs = { photos: photoPicker, camera: cameraPicker, file: picker }
  const setPicker = useAttachPickers((s) => s.set)
  useEffect(() => {
    setPicker(draftKey, () => picker.current?.click()) // ⌘K's "Attach a file…"
    return () => setPicker(draftKey, null)
  }, [draftKey, setPicker])

  /** What the textarea holds now, from the store: written from outside (Live mode) just before a send, it is
   *  there before this textarea has rendered it. */
  const now = () => {
    const state = useDrafts.getState()
    const nowText = state.drafts[draftKey] ?? ''
    const nowQuotes = state.quotes[draftKey] ?? NO_QUOTES
    return { text: nowText, quotes: nowQuotes, message: withQuotes(nowQuotes, nowText) }
  }

  // Send pressed while files are still uploading: it goes once they are done (or failed, or removed).
  const [waiting, setWaiting] = useState<AbortSignal>()
  const submit = () => {
    if (send.isPending) return
    if (textDialog) {
      if (dialogDraft.trim() && !send.isPending)
        send.mutate(
          { text: dialogDraft.trim(), enter: true, dialogRule: textDialog.rule },
          { onSuccess: () => setDialogDraft((current) => (current === dialogDraft ? '' : current)) },
        )
      return
    }
    if (pictures.pending) return // a picture is still being made small: Send waits for it
    if (files.uploading) return setWaiting(files.signal)
    setWaiting(undefined)
    if (attached) return void submitAttached(draftKey, now(), (track ? sendTracked : send).mutateAsync, track)
    const { text, quotes, message } = now()
    if (!message) return
    const [sentText, sentQuotes] = [text, quotes]
    const tracked = track?.(message)
    if (tracked) {
      // Shown in the conversation already, as on its way; if it fails, it says so there, with Retry.
      setText('')
      setQuotes(draftKey, [])
      sendTracked.mutate({ text: message, enter: true }, { onSuccess: tracked.sent, onError: tracked.failed })
      return
    }
    send.mutate(
      { text: message, enter: true },
      {
        onSuccess: () => {
          // Typed on (or quoted more) while it was sending: keep what is newer.
          const now = useDrafts.getState()
          if ((now.drafts[draftKey] ?? '') === sentText) setText('')
          if (now.quotes[draftKey] === sentQuotes) setQuotes(draftKey, [])
        },
      },
    )
  }

  /** In a quote's own reply: Enter goes on to the message textarea, the caret at its end (sending is from there);
   *  Shift+Enter, an input method's Enter, and return on a phone are new lines. */
  const replyKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    const picking = e.nativeEvent.isComposing || e.keyCode === 229
    if (e.key !== 'Enter' || e.shiftKey || picking || touch) return
    e.preventDefault()
    const el = textarea.current
    el?.focus()
    el?.setSelectionRange(el.value.length, el.value.length)
  }

  const mentions = useTokenMenu(mention, textarea, draft, setText)
  const slash = useTokenMenu(textDialog ? undefined : commands, textarea, draft, setText)
  const editing = useComposerKeys(textarea, draftKey, draft, setText) // Ctrl+U, ↑/↓ through what was sent
  // Words written in from outside (Live mode): the textarea's border glows a moment, in place of an echo.
  const landed = useDrafts((s) => s.landed[draftKey] ?? 0)
  const [glow, setGlow] = useState(false)
  const seenLanding = useRef(landed)
  useEffect(() => {
    if (landed === seenLanding.current) return
    seenLanding.current = landed
    setGlow(true)
    const timer = setTimeout(() => setGlow(false), 900)
    return () => clearTimeout(timer)
  }, [landed])

  // Send from outside the page (Live mode's "send"), exactly as the Send button does.
  const submitNow = useRef<() => 'sent' | 'empty'>(() => 'empty')
  submitNow.current = () => {
    if (!now().message.trim() && !pictures.items.length && !files.items.length) return 'empty'
    submit()
    return 'sent'
  }
  useEffect(() => {
    submitters.set(draftKey, () => submitNow.current())
    return () => void submitters.delete(draftKey)
  }, [draftKey])
  const submitLater = useRef(submit)
  submitLater.current = submit
  useEffect(() => {
    if (waiting && !waiting.aborted && !files.uploading && !pictures.pending) submitLater.current()
  }, [waiting, files.uploading, pictures.pending])

  // Nothing in the box (no words, quotes or pictures): ⌘↵ sends the agent's suggestion, if one shows.
  const empty = !draft.trim() && !quotes.length && !pictures.items.length && !files.items.length
  // Taken: gone from here at once, and not taken again until the screen shows a suggestion anew (a second
  // ⌘↵ would only be refused: the agent is at work on the first).
  const [taken, setTaken] = useState<string | null>(null)
  useEffect(() => {
    if (suggestion !== taken) setTaken(null)
  }, [suggestion, taken])
  const offered = empty && suggestion && suggestion !== taken ? suggestion : null
  const takeRef = useRef<() => boolean>(() => false)
  takeRef.current = () => {
    if (!offered || accept.isPending) return false
    setTaken(offered)
    accept.mutate(offered)
    return true
  }
  // Live's ⌘↵ (it comes first) takes it through here when Live is idle.
  useEffect(() => {
    if (!offered) return
    setSuggestionTaker(() => takeRef.current())
    return () => setSuggestionTaker(null)
  }, [offered])
  // A suggestion not taken (the screen changed under it) says so for a moment, then goes.
  useEffect(() => {
    if (!accept.isError) return
    const timer = setTimeout(() => accept.reset(), BANNER_MS)
    return () => clearTimeout(timer)
  }, [accept.isError, accept])

  // The key pad driven from a computer's keyboard: while it shows and the box is empty (nothing typed, quoted
  // or attached), a key of `PAD_OF` (or Shift+Tab) goes to the agent as a tap of its pad key would, and the
  // key shows pressed. Anything in the box: the keys edit and send it as always. Not on a phone.
  const blank = !draft && !quotes.length && !pictures.items.length && !files.items.length
  const [held, setHeld] = useState<string | null>(null)
  const digitKey = (e: KeyboardEvent<HTMLTextAreaElement>) =>
    !!promptKeys && promptDigits && matches('padDigits', e.nativeEvent) && performance.now() >= digitsFrom.current
  const padKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (!(open || promptKeys) || touch || !blank || e.nativeEvent.isComposing || e.keyCode === 229) return undefined
    if (!open && !digitKey(e)) return undefined
    const key = padKeyOf(e) ?? (digitKey(e) ? e.key : undefined)
    return key && (PAD_KEYS.includes(key) || DIGITS.has(key)) && (!keys.length || keys.includes(key)) ? key : undefined
  }

  const keyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    const pad = padKey(e)
    if (pad) {
      e.preventDefault()
      e.stopPropagation() // Escape is the agent's here: no panel or overlay closes on it
      setHeld(pad)
      if (!e.repeat || (REPEATS.has(pad) && !guardedKeys.includes(pad))) guarded.press(pad)
      return
    }
    if (mentions.onKeyDown(e)) return // the mention menu's: Up/Down, Enter/Tab to insert, Esc
    if (slash.onKeyDown(e)) return // the slash commands' the same: Enter inserts, never sends
    if (!textDialog && editing.onKeyDown(e)) return
    const command = MAC ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey
    if (e.key === 'Enter' && command && !e.shiftKey && !e.altKey && keySends && takeRef.current()) {
      e.preventDefault()
      return
    }
    // Not the Enter that picks an input method's word (Safari ends the composition first: 229).
    const picking = e.nativeEvent.isComposing || e.keyCode === 229
    if (e.key !== 'Enter' || e.shiftKey || picking) return
    if (quoteOnly && !armed) {
      // A quote alone is never sent by a stray Enter: on to the line under it, to write the reply.
      e.preventDefault()
      setArmed(true)
      const el = textarea.current
      el?.focus()
      el?.setSelectionRange(el.value.length, el.value.length)
      return
    }
    if (!touch) {
      e.preventDefault()
      if (!textDialog) editing.recordSend()
      submit()
    }
  }

  // One row (the controls either side of the text) while the text takes a line and no chip shows; two (the
  // text on top, the toolbar under it) once it needs more, or a chip shows. Measured after each change of the
  // text or its width, before paint (`nextRows`: with some slack, so it does not flicker at the boundary).
  const [wrap, setWrap] = useState<RowState>({ rows: 'one', wrappedAt: 0 })
  const rows = chips || wrap.rows === 'two' ? 'two' : 'one'
  useLayoutEffect(() => {
    const el = textarea.current
    if (!el) return
    const measure = () => setWrap((state) => nextRows(state, linesOf(el), el.value.length))
    // Emptied (a send clears it): back to one row a frame later, not in the frame the sent message comes into
    // the conversation, so its end-following sees the new row land and then the box shrink, each on its own.
    let later = 0
    if (!el.value && wrap.rows === 'two') later = requestAnimationFrame(measure)
    else measure()
    // The web font arriving re-wraps the text inside a box that keeps its size: no resize to hear of it.
    const stopFonts = onFontsLoaded(() => el.value && measure())
    const watch = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => el.value && measure())
    watch?.observe(el)
    return () => {
      cancelAnimationFrame(later)
      watch?.disconnect()
      stopFonts()
    }
  }, [draft, rows, wrap.rows])
  const panelLabel = textDialog ? 'keys' : choices.camera ? 'keys, camera and files' : 'keys and files'
  return (
    <div ref={composer} className="flex flex-col gap-2">
      {send.isError ? (
        <Banner tone="error" aligned action={<Dismiss onClick={() => send.reset()} />}>
          {send.error.message}
        </Banner>
      ) : null}
      {accept.isError ? (
        <Banner tone="error" aligned action={<Dismiss onClick={() => accept.reset()} />}>
          Not sent: {accept.error.message}
        </Banner>
      ) : null}
      {pictures.error ? (
        <Banner tone="error" aligned action={<Dismiss onClick={pictures.dismissError} />}>
          {pictures.error}
        </Banner>
      ) : null}
      {files.notice ? (
        <Banner tone="error" aligned action={<Dismiss onClick={files.dismissNotice} />}>
          {files.notice}
        </Banner>
      ) : null}
      {above}
      {/* The + panel, the swap for the box while speaking, and the box: no gap of their own, so the panel's
          fold (its own padding below) is all that moves; the box never jumps. */}
      <div className="flex flex-col">
        <Fold open={open}>
          <div className="flex flex-col gap-2 pb-2">
            {guarded.hint ? (
              <Banner tone="warning" aligned>
                {guarded.hint}
              </Banner>
            ) : null}
            <KeyPad keys={keys} guarded={guardedKeys} onKey={guarded.press} held={held} />
            {textDialog ? null : <PanelAttach refs={pickers} camera={choices.camera} />}
          </div>
        </Fold>
        {cover ? <div className="flex items-end">{cover}</div> : null}
        {/* One box holds it all: the pictures and what the message quotes, then what is typed, then the
            toolbar at its bottom (it grows upward with the text). Nothing of the composer is outside it. */}
        <form
          hidden={!!cover}
          data-component="composer"
          data-landed={glow || undefined}
          data-rows={rows}
          className={composerField({ glow, rows })}
          onDragOver={(e) => e.dataTransfer.types.includes('Files') && e.preventDefault()}
          onDrop={(e) => {
            if (!e.dataTransfer.files.length) return
            e.preventDefault()
            attach(e.dataTransfer.files)
          }}
          onSubmit={(e) => {
            e.preventDefault()
            if (takeRef.current()) return // the box empty: Send takes the agent's suggestion
            if (!textDialog) editing.recordSend()
            submit()
          }}
        >
          <ComposerSize size={size}>
            {note || pictures.items.length || pictures.pending || files.items.length || quotes.length ? (
              <div className={composerTop}>
                {note ? (
                  // Quiet: what happens to every message here, with what can be done about it.
                  <p data-component="composer note" className={composerNoteLine} title={note}>
                    <span className="min-w-0 flex-1 truncate">{note}</span>
                    {noteAction ? <span className="shrink-0">{noteAction}</span> : null}
                  </p>
                ) : null}
                {pictures.items.length || pictures.pending || files.items.length ? (
                  <AttachmentRow>
                    {pictures.items.length || pictures.pending ? (
                      <ImageCards items={pictures.items} pending={pictures.pending} onRemove={pictures.remove} />
                    ) : null}
                    {files.items.length ? <FileCards items={files.items} onRetry={files.retry} onRemove={files.remove} /> : null}
                  </AttachmentRow>
                ) : null}
                {quotes.length ? (
                  <QuoteCards
                    quotes={quotes}
                    onChange={(list) => setQuotes(draftKey, list)}
                    onKeyDown={replyKeyDown}
                    replied={replied}
                    mention={mention}
                    draftKey={draftKey}
                  />
                ) : null}
              </div>
            ) : null}
            <ToolbarGroup side="lead" rows={rows}>
              <ToolbarButton
                variant={open ? 'secondary' : 'ghost'}
                aria-label={`${open ? 'Hide' : 'Show'} ${panelLabel}`}
                aria-expanded={open}
                title={`${open ? 'Hide keys' : `Keys: esc, ^C, ^U, ⇧tab, arrows, enter${textDialog ? '' : choices.camera ? '; camera, files' : '; files'}`}${touch ? '' : `\n${DRIVES}`}`}
                onPointerDown={keepFocus} // keep the phone keyboard as it is
                onClick={() => setOpen(!open)}
              >
                <Plus className={cn(look.turning, open && 'rotate-45')} />
              </ToolbarButton>
              {choices.photos ? <PhotoButton picker={photoPicker} /> : null}
              {chips}
            </ToolbarGroup>
            <Textarea
              ref={textarea}
              data-component="message box"
              rows={1}
              enterKeyHint={touch ? 'enter' : 'send'}
              value={draft}
              autoComplete={textDialog?.login ? 'off' : undefined}
              spellCheck={textDialog?.login ? false : undefined}
              placeholder={
                offered
                  ? touch || !keySends
                    ? `Send takes: ${offered}`
                    : `${SEND_KEYS} or Send: ${offered}`
                  : !quotes.length
                    ? textDialog?.login
                      ? 'Login code'
                      : 'Message the agent'
                    : armed && !touch
                      ? 'Add a message, or Enter again to send'
                      : 'Add a message'
              }
              aria-label={textDialog?.login ? 'Login code' : 'Message the agent'}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={keyDown}
              onKeyUp={() => setHeld(null)}
              onSelect={() => {
                mentions.sync()
                slash.sync()
              }}
              onBlur={() => {
                setHeld(null)
                mentions.close()
                slash.close()
              }}
              onPaste={(e) => {
                if (!e.clipboardData.files.length) return
                e.preventDefault() // a screenshot or a copied file: attached, not its file name typed
                attach(e.clipboardData.files)
              }}
              bare
              className={composerText({ rows, size })}
            />
            {mentions.menu}
            {slash.menu}
            <AttachPickers
              refs={pickers}
              onPicked={(list) => {
                attach(list)
                setOpen(false) // added: the panel has done its part
              }}
            />
            <ToolbarGroup side="end" rows={rows}>
              {extra}
              <SendButton
                offered={offered}
                uploading={files.uploading > 0}
                waiting={Boolean(waiting && !waiting.aborted)}
                narrow={narrow}
                disabled={offered ? accept.isPending : send.isPending || pictures.pending > 0 || (!message && !attached)}
              />
            </ToolbarGroup>
          </ComposerSize>
        </form>
      </div>
    </div>
  )
}

/** How long a passing error (a suggestion the screen no longer had) stays. */
const BANNER_MS = 6000

/** A composer banner's ×: it goes now (each also goes by itself when what it said passes). */
function Dismiss({ onClick }: { onClick: () => void }) {
  return (
    <Button variant="ghost" size="icon-xs" aria-label="Dismiss" onClick={onClick}>
      <X aria-hidden />
    </Button>
  )
}
