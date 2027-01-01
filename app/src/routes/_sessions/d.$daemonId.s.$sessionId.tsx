import { MessageSquarePlus } from 'lucide-react'
import { SideChatButton } from '@/features/side-chat/components/side-chat-button'
import { SideChatPanel } from '@/features/side-chat/components/side-chat-panel'
import { useSideChatStore } from '@/features/side-chat/store'
import { quoteOf } from '@/features/terminal/quotes'
import { Link, createFileRoute, useNavigate } from '@tanstack/react-router'
import { BookPlus, History, Info, MessagesSquare, Reply, SquareTerminal, Unplug } from 'lucide-react'
import { useDeferredValue, useEffect, useMemo, useRef, useState } from 'react'
import { QueryState } from '@/components/query-state'
import { Banner } from '@/components/ui/banner'
import { EmptyState } from '@/components/ui/empty-state'
import { HeaderStrip, headerGridScope } from '@/components/ui/header-grid'
import { Pane } from '@/components/ui/pane'
import { Pager } from '@/components/ui/pager'
import { Segmented } from '@/components/ui/segmented'
import { CodeActionContext, type CodeAction } from '@/components/ui/code-block'
import { SelectionAction } from '@/components/ui/selection-action'
import { useContainSelection } from '@/components/ui/use-contain-selection'
import { StatusIcon } from '@/components/ui/status-icon'
import { AsideLine, DockedPrompt, promptTitle } from '@/features/approval/components/docked-prompt'
import { useDraftHeld } from '@/features/terminal/hooks/use-draft-held'
import { PanelStrip } from '@/features/approval/components/panel-strip'
import { PANEL_KIND, runtimeLabel } from '@/lib/agent-state'
import { useConversation, useConversationFrom } from '@/features/conversation/api/use-conversation'
import { useOlderItems } from '@/features/conversation/api/use-older-items'
import { useDaemonMe } from '@/features/daemons/api/use-daemon-me'
import { ConversationView } from '@/features/conversation/components/conversation-view'
import { extractStreamingReply } from '@/features/conversation/model/streaming-reply'
import { PlanUsageChip } from '@/features/plan-usage/components/plan-usage-chip'
import { useDaemonSessions, useSession } from '@/features/sessions/api/use-sessions'
import { useMentionSource } from '@/features/mentions/hooks/use-mention-source'
import { useSlashSource } from '@/features/slash-commands/hooks/use-slash-source'
import { SessionActionsMenu } from '@/features/sessions/components/session-actions-menu'
import { SessionSkeleton } from '@/features/sessions/components/session-skeleton'
import { ContinueLink } from '@/features/sessions/components/continue-dialog'
import { StartingFresh } from '@/features/sessions/components/starting-fresh'
import { FullScreenItem } from '@/features/sessions/components/full-screen-item'
import { canFullScreen, usePanes } from '@/lib/layout-prefs'
import { useLayoutDrawer } from '@/lib/layout-drawer'
import { ShowPanes } from '../-panes'
import { SessionHeader } from '@/features/sessions/components/session-header'
import { UnansweredNotice } from '@/features/sessions/components/unanswered'
import { InterruptedState } from '@/features/sessions/components/interrupted'
import { ApiError } from '@/lib/api/client'
import { useSeenWhileOpen } from '@/features/sessions/hooks/use-seen-while-open'
import { shownView, useSessionViews, type SessionView as View } from '@/features/sessions/store'
import { useSendInput } from '@/features/terminal/api/use-terminal'
import { HeldInputControls } from '@/features/terminal/components/held-input-controls'
import { UnsentNotice } from '@/features/terminal/components/unsent-notice'
import { InputBar } from '@/features/terminal/components/input-bar'
import { SendNowButton, SendNowChip, SendNowLine } from '@/features/terminal/components/send-now'
import { TerminalMenuItems } from '@/features/terminal/components/terminal-menu-items'
import { TerminalView } from '@/features/terminal/components/terminal-view'
import { useSendNow } from '@/features/terminal/hooks/use-send-now'
import { useSessionTerminal } from '@/features/terminal/hooks/use-session-terminal'
import { draftKey, useDrafts, useTerminalPrefs } from '@/features/terminal/store'
import { MicButton } from '@/features/voice/components/mic-button'
import { LiveBar, LiveButton, LiveChip, useLiveChipShown } from '@/features/voice/components/live'
import { PlayButton, PlayMenuItem, ReadAloudDock } from '@/features/voice/components/play-button'
import { PHONE_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useControlSize } from '@/lib/use-control-size'
import { DictionaryQuickAdd } from '@/features/voice/components/dictionary'
import { useLive } from '@/features/voice/live/engine'
import { setLiveOps, setLiveTarget } from '@/features/voice/live/engine'
import { useJump } from '@/features/conversation/jump'
import { useStreamSubscription } from '@/lib/api/streams'
import { useSpeech } from '@/features/voice/live/speech'
import { draftBox } from '@/features/terminal/draft-box'
import { VoiceBar } from '@/features/voice/components/voice-bar'
import { useDictation } from '@/features/voice/hooks/use-dictation'
import { composerNote, entryKey, waitingNote } from '@/features/sessions/model/facets'
import type { Session } from '@/lib/api/types'
import { useOutgoing } from '@/lib/use-outbox'
import { withKeys } from '@/lib/shortcuts'
import { useShortcut } from '@/lib/use-shortcut'
import { directPlace, useFallback } from '@/lib/daemons/fallback'
import { useDaemonsStore } from '@/lib/daemons/store'
import { FooterBar } from '@/components/ui/bar'
import { ink, look } from '@/components/ui/intents'
import { SessionTriggerApprovals } from '@/features/triggers/components/approval-card'
import { FilePreviewDialog } from '@/features/conversation/components/file-preview-dialog'
import { useFilePreviewStore } from '@/features/conversation/file-preview-store'
import { PinTabButton } from '@/features/sessions/components/pin-tab-button'
import { SessionOptionsButton } from '@/features/sessions/components/session-options-button'
import { useSessionTabs } from '@/features/sessions/tabs-store'
import type { ShownOutgoing } from '@/lib/outbox'
import { base64 } from '@/features/terminal/images'

/** States in which an agent shows a dialog of its own instead of its prompt. */
const DIALOG_STATES = new Set(['needs_permission', 'needs_answer', 'needs_trust', 'plan_review'])

export const Route = createFileRoute('/_sessions/d/$daemonId/s/$sessionId')({ component: SessionPage })

/** While a hub is down, its node's session is reached directly, and back once the hub answers: the page
 *  follows it there, its draft and quotes with it (`lib/daemons/fallback.ts`). */
function useFollowFallback(daemonId: string, sessionId: string) {
  const navigate = useNavigate()
  const down = useFallback((f) => f.down)
  const daemons = useDaemonsStore((s) => s.daemons)
  useEffect(() => {
    const to = directPlace(daemons, daemonId, sessionId, down)
    if (!to) return
    const drafts = useDrafts.getState()
    const [from, there] = [draftKey(daemonId, sessionId), draftKey(to.daemonId, to.sessionId)]
    if (drafts.drafts[from] && !drafts.drafts[there]) drafts.setDraft(there, drafts.drafts[from])
    if (drafts.quotes[from]?.length && !drafts.quotes[there]?.length) drafts.setQuotes(there, drafts.quotes[from])
    void navigate({ to: '/d/$daemonId/s/$sessionId', params: to, search: true, replace: true })
  }, [daemons, daemonId, sessionId, down, navigate])
}

function SessionPage() {
  const { daemonId, sessionId } = Route.useParams()
  useFollowFallback(daemonId, sessionId)
  const query = useSession(daemonId, sessionId)
  return (
    <QueryState query={query} skeleton={<SessionSkeleton />} page>
      {() =>
        query.session ? (
          // Keyed: another session starts from its own defaults (view, history depth, fit).
          <SessionView key={`${daemonId}/${sessionId}`} daemonId={daemonId} session={query.session} />
        ) : (
          // Its hub's list came and it is not there: ended, or archived on another device (a notification
          // can outlive both). Said at once, with where to look.
          <div className="flex flex-1 items-center justify-center p-6">
            <EmptyState title="This session is not here any more">
              <p className={ink.hint}>It ended, or was archived.</p>
              <span className="flex gap-4">
                <Link to="/" search={{ view: 'archived' }} className={ink.link}>
                  Archived sessions
                </Link>
                <Link to="/" search={true} className={ink.link}>
                  All sessions
                </Link>
              </span>
            </EmptyState>
          </div>
        )
      }
    </QueryState>
  )
}

/** Header; what the agent is waiting for, if anything; the terminal or the conversation (a session with
 *  both offers a switch, conversation first, and a swipe between them, and opens on the one it was left on); the
 *  input bar.
 *  Swiping right past the first view pulls the list open (a drawer on phones). An archived session is its
 *  conversation only; one whose node is offline says so, read only. */
function SessionView({ daemonId, session }: { daemonId: string; session: Session }) {
  const { screen, conversation: hasConversation } = session.capabilities
  // `@` in the message box: the sessions to mention, from the same list the page already has.
  const mention = useMentionSource(daemonId, session, useDaemonSessions(daemonId).data)
  const commands = useSlashSource(session?.runtime)
  // While Live is on, a word selected on screen can be added to the voice dictionary (`DictionaryQuickAdd`).
  const liveOn = useLive((s) => s.phase !== 'off' && s.phase !== 'error')
  const liveBusyNow = useLive((s) => s.speaking || s.pending > 0) // hearing or writing what is said
  // Read aloud: this session's turns, said when they end (the daemon summarizes only what is listened to).
  const readAloud = useSpeech((s) => s.readAloud)
  useStreamSubscription(daemonId, liveOn && readAloud ? { type: 'subscribe', topic: 'spoken', session_id: session.id, history: 0 } : null)
  const [dictionaryWord, setDictionaryWord] = useState<string | null>(null)
  const key = entryKey(daemonId, session.id)
  const chosen = useSessionViews((s) => s.views[key])
  const choose = useSessionViews((s) => s.setView)
  const setView = (to: View) => choose(key, to)
  // The one chosen, where the session has it (a conversation can turn up after it opened).
  const view: View = shownView(chosen, { screen, conversation: hasConversation })
  // Both stay live while the session is open, so a swipe between them shows each as it is now (and the
  // pane keeps its fit, instead of being given back and fitted again).
  const terminal = useSessionTerminal(daemonId, session, screen)
  const conversation = useConversation(daemonId, session.id, hasConversation, session.state === 'idle') // a turn's end: checked at once
  // An interrupted session shows its conversation read-only when its daemon can read it from where it is kept;
  // one whose transcript or store is gone from there (503) says so in its panel, calmly: nothing to show.
  const keptGone = Boolean(session.interrupted_at) && conversation.error instanceof ApiError && conversation.error.status === 503
  const hidden = Boolean(session.offline || (session.interrupted_at && (!hasConversation || keptGone)))
  // A search led here: its item, from the latest items if they reach it, else read where it is.
  const jump = useJump((s) => (s.to?.key === key ? s.to.seq : null))
  const clearJump = useJump((s) => s.clear)
  const older = useOlderItems(daemonId, session.id, conversation.data) // what the reader scrolled up to, with the latest
  const inLatest = jump !== null && (older.items ?? []).some((i) => i.seq === jump)
  const earlier = useConversationFrom(daemonId, session.id, jump !== null && conversation.data && !inLatest ? jump : null)
  const shownConversation = earlier.data && jump !== null && !inLatest ? earlier.data : (older.items ?? [])
  useEffect(() => {
    if (jump !== null && hasConversation && view !== 'conversation') setView('conversation')
  }, [jump]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => void (useJump.getState().to?.key === key && useJump.getState().clear()), [key])
  // What was sent and is not in the conversation yet, shown at its end.
  // Working (or stopped on a prompt mid-turn): what is sent waits in the agent's queue.
  const active = session.state !== 'idle' && session.state !== 'error' && session.state !== 'unknown'
  const dialogShown = DIALOG_STATES.has(session.state)
  const atPrompt = !!session.capabilities.holds_dialog_input && dialogShown
  const textDialog =
    session.pending?.takes_text && session.matched_rule ? { rule: session.matched_rule, login: !!session.pending.login } : undefined
  const outgoing = useOutgoing(
    daemonId,
    session.id,
    hasConversation ? conversation.data : undefined,
    active,
    atPrompt,
    session.capabilities.shell_prefixes,
    !!session.capabilities.submit_checked, // older daemons: absent, so waited for as any message
  )
  const streamingReply = useMemo(() => {
    if (session.state !== 'busy' || terminal.stale || !terminal.ansi || (earlier.data && jump !== null && !inLatest)) return null
    const outgoingTexts = outgoing.pending.map((m) => m.text).filter((t): t is string => Boolean(t))
    return extractStreamingReply(terminal.ansi, shownConversation, outgoingTexts)
  }, [session.state, terminal.stale, terminal.ansi, earlier.data, jump, inLatest, shownConversation, outgoing.pending])
  // What waits in the agent's queue can be sent in now: under its message in the conversation, else (the
  // terminal, or a message not sent from this page) as a chip in the composer's toolbar.
  const now = useSendNow(daemonId, session.id, session.queue)
  const nowAction = <SendNowButton now={now} />
  const nowLine = <SendNowLine now={now} />
  const queuedShown = view === 'conversation' && outgoing.pending.some((m) => m.state === 'queued')
  // The composer's chips: Live while it is on, Send now while a message is queued (and not shown with Send now under it).
  const nowChip = !queuedShown && (session.queue === 'ready' || session.queue === 'draft')
  const setFit = useTerminalPrefs((s) => s.setFit)
  const pullDrawer = useLayoutDrawer((s) => s.pull) // a swipe right on the first page: the panes the layout hides
  const { listInDrawer, split, readingIn } = usePanes(true)
  const canPinTab = useSessionTabs((s) => s.enabled) && split
  const both = screen && hasConversation
  // Alt+V: the other view (as the header's switch).
  useShortcut('view', () => setView(view === 'conversation' ? 'terminal' : 'conversation'), both)
  useSeenWhileOpen(daemonId, session)
  const views = useRef<HTMLDivElement>(null)
  // A selection dragged out in the views stays there (never into the session list beside them).
  useContainSelection(views)
  const addQuote = useDrafts((s) => s.addQuote)
  const setDraft = useDrafts((s) => s.setDraft)
  // Spoken words go into the message box after what is typed, to read before sending.
  const dictation = useDictation(daemonId, !!useDaemonMe(daemonId).data?.features.asr, (said) => {
    const key = draftKey(daemonId, session.id)
    const typed = useDrafts.getState().drafts[key]?.trimEnd()
    setDraft(key, typed ? `${typed} ${said}` : said)
  })
  const writable = !session.archived_at && !session.offline && (!session.interrupted_at || session.sleeping === true)
  const canSideChat = writable && !session.fresh_start && session.capabilities.side_chat
  const openSideChat = useSideChatStore((s) => s.open)
  // Live's chip stays while it fades out (`useLiveChipShown`): the box keeps its two rows until it has gone.
  const liveChipShown = useLiveChipShown(liveOn)
  const liveChip = dictation.available && liveChipShown
  // Live mode (hands-free voice): this page is the one in front while it shows, and its box takes the words.
  useEffect(() => {
    if (!writable) return
    setLiveOps(draftBox)
    setLiveTarget({ daemonId, sessionId: session.id })
    return () => setLiveTarget(null)
  }, [daemonId, session.id, writable])
  const fill = useDrafts((s) => s.fill)
  // An agent whose prompt runs a message starting with "!" in its shell (`capabilities.bang_commands`): a code
  // block can be put in the message box as one, to read and send (or not). Not where nothing types into a
  // terminal (Remote Control, headless), nor for an agent without such a shell.
  const runAsCommand = useMemo<CodeAction | null>(
    () =>
      writable && screen && session.capabilities.bang_commands
        ? {
            label: 'Put in the message box as a ! command',
            icon: SquareTerminal,
            onAction: (code) => fill(draftKey(daemonId, session.id), `!${code}`),
          }
        : null,
    [writable, screen, session.capabilities.bang_commands, session.id, daemonId, fill],
  )
  const send = useSendInput(daemonId, session.id)
  // A reply the agent offered (its next step), sent like one typed: shown on its way; if it fails, said so
  // there with Retry.
  const reply = (text: string) => {
    const tracked = outgoing.track?.(text)
    send.mutate({ text, enter: true }, { onSuccess: tracked?.sent, onError: tracked?.failed })
  }
  // One that did not go in (or failed), sent again as a new message.
  const resend = async (message: ShownOutgoing) => {
    outgoing.dismiss(message.id)
    if (message.images?.length || message.attachments?.length) {
      const tracked = outgoing.track?.(message.text, {
        ...(message.images?.length ? { images: message.images } : {}),
        ...(message.files?.length ? { files: message.files } : {}),
        ...(message.attachments?.length ? { attachments: message.attachments } : {}),
      })
      try {
        const encoded = await Promise.all(
          (message.images ?? []).map(async (img) => ({ media_type: img.type, data: await base64(img.blob, new AbortController().signal) })),
        )
        send.mutate(
          {
            text: message.text,
            enter: true,
            images: encoded,
            ...(message.attachments?.length ? { attachments: message.attachments } : {}),
          },
          { onSuccess: tracked?.sent, onError: tracked?.failed },
        )
      } catch (error) {
        tracked?.failed(error instanceof Error ? error : new Error('Could not read that picture.'))
      }
      return
    }
    reply(message.text)
  }

  // Claude Code (2.1.322+) moves the conversation to the background on ← at an empty prompt, working or
  // not: wherever its prompt shows (not a dialog of its own), the pad's ← asks first (the line may be
  // empty; the screen cannot tell reliably).
  const guardKey = (key: string) =>
    key === 'Left' && session.capabilities.left_backgrounds && !dialogShown
      ? `On an empty prompt, ← moves this conversation to the background in ${session.runtime_label || 'its agent'}. Tap again to send.`
      : null
  // The agent's prompt: docked where the message box is while the conversation shows (or there is no terminal);
  // with the terminal in front, it is answered there (it draws it), a line over it saying so, the key pad open
  // and the digits going to it. "Reply" puts it aside for the message box, until the next prompt.
  const prompt = session.needs_attention && session.pending ? session.pending : null
  const promptId = prompt ? (prompt.request_id ?? `${prompt.kind ?? ''}:${prompt.tool_name ?? ''}:${prompt.detail ?? ''}`) : null
  const inTerminal = !!prompt && !!screen && view === 'terminal' && !hidden
  const docked = !!prompt && !inTerminal
  const [asideFor, setAsideFor] = useState<string | null>(null)
  // Never over a message box in use: a prompt that comes while it has the focus, holds a draft or takes Live's
  // words starts aside (its line over the box), so the focus stays, a digit typed stays text, and Live's chip
  // stays in sight. Decided once per prompt, as it comes (while rendering: no frame shows the box covered).
  const [composerFocused, setComposerFocused] = useState(false)
  const draftHeld = useDraftHeld(daemonId, session.id)
  const [promptSeen, setPromptSeen] = useState<string | null>(null)
  if (promptId !== promptSeen) {
    setPromptSeen(promptId)
    if (promptId && writable && (composerFocused || draftHeld || liveOn)) setAsideFor(promptId)
  }
  const aside = docked && writable && asideFor === promptId
  const coversComposer = docked && !aside && !prompt.takes_text
  const termItems = view === 'terminal' && !!screen
  // The header (and the message box) show at once; the views, the costly part (a terminal's lines, a
  // conversation's Markdown), come in a render of their own right after, which React does in the
  // background: the click that opened the session paints first, and a quick click on to another session
  // is not held up by this one's views. Their room is kept meanwhile, so nothing moves.
  const previewPath = useFilePreviewStore((s) => s.byKey[key]?.path ?? null)
  const openPreviewFile = useFilePreviewStore((s) => s.open)
  const closePreviewFile = useFilePreviewStore((s) => s.close)
  const viewsReady = useDeferredValue(true, false)
  const fullScreen = canFullScreen()
  // What the header shows follows the width (a phone's keeps the view switch and the menu; read aloud goes into
  // the menu); how large its controls are follows the pointer (40 px for a finger).
  const phone = useMediaQuery(PHONE_QUERY)
  const controlSize = useControlSize()
  const play = { daemonId, sessionId: session.id, reply: session.last_message, name: session.name }
  const playItem = phone && !!session.last_message
  // The header grid: with the list in the drawer, the header's lead zone holds what shows it (a back
  // chevron on a phone), and the strips under the header line up with it (`header-grid.tsx`).
  const grid = headerGridScope(listInDrawer)
  return (
    <div className="flex min-h-0 min-w-0 flex-1">
      <Pane
        className={`flex-1 ${grid.className}`}
        data-lead-zone={grid['data-lead-zone']}
        aria-label={session.name}
        data-component="session"
      >
        <SessionHeader
          daemonId={daemonId}
          session={session}
          zone={listInDrawer ? <ShowPanes list variant={phone ? 'back' : 'panel'} size="md" /> : null}
          actions={
            <>
              {/* The session alone on screen (no sidebar, no list): the page's one plan-usage chip is here. */}
              {readingIn === 'session' ? <PlanUsageChip density="compact" /> : null}
              {canPinTab ? <PinTabButton daemonId={daemonId} sessionId={session.id} name={session.name} size={controlSize} /> : null}
              {phone ? null : <PlayButton {...play} size={controlSize} />}
              {canSideChat ? (
                <SideChatButton daemonId={daemonId} sessionId={session.id} sessionKey={canSideChat || key} size={controlSize} />
              ) : null}
              {session.capabilities.reconfigure && !session.archived_at ? (
                <SessionOptionsButton daemonId={daemonId} session={session} size={controlSize} />
              ) : null}
              {screen && hasConversation ? (
                <Segmented
                  aria-label="Show"
                  size={controlSize}
                  value={view}
                  onChange={setView}
                  options={[
                    {
                      value: 'conversation',
                      label: <MessagesSquare aria-label="Conversation" className="size-4" />,
                      title: withKeys('Conversation', 'view'),
                    },
                    {
                      value: 'terminal',
                      label: <SquareTerminal aria-label="Terminal" className="size-4" />,
                      title: withKeys('Terminal', 'view'),
                    },
                  ]}
                />
              ) : null}
              <SessionActionsMenu
                daemonId={daemonId}
                session={session}
                size={controlSize}
                items={
                  termItems || fullScreen || playItem ? (
                    <>
                      {playItem ? <PlayMenuItem {...play} /> : null}
                      {termItems ? <TerminalMenuItems sessionId={session.id} fit={terminal.fit} /> : null}
                      {fullScreen ? <FullScreenItem /> : null}
                    </>
                  ) : undefined
                }
              />
            </>
          }
        />

        {session.trigger_approvals?.length ? (
          // Triggers its agent made, waiting on the owner, over both its views.
          <div className={`${look.bar.bottom} flex max-h-[45%] shrink-0 flex-col gap-3 overflow-y-auto p-3 sm:px-4`}>
            <SessionTriggerApprovals daemonId={daemonId} session={session} />
          </div>
        ) : null}

        {inTerminal ? (
          // The terminal draws the prompt: answered there with the keys (the pad opens for it). A line says so.
          <HeaderStrip
            icon={<StatusIcon state={session.state} />}
            action={hasConversation ? 'Answer here' : undefined}
            onClick={hasConversation ? () => setView('conversation') : undefined}
          >
            Needs you: {promptTitle(prompt, runtimeLabel(session))}
          </HeaderStrip>
        ) : null}

        {session.held_inputs?.length || session.login_input_notice_id || session.held_not_sent ? (
          <HeldInputControls daemonId={daemonId} session={session} />
        ) : null}

        {!session.needs_attention && session.pending?.kind === PANEL_KIND ? (
          // The agent's own panel the owner opened (/config…): nothing asked, only a way to close it.
          <PanelStrip daemonId={daemonId} sessionId={session.id} pending={session.pending} />
        ) : null}

        {session.in_background ? (
          // The agent moved the conversation to a process of its own (`left_backgrounds`): it runs on there, listed here.
          <HeaderStrip icon={<Info />} wrap>
            {runtimeLabel(session)} moved this conversation to the background. It goes on there; Enter in the terminal shows it again.
          </HeaderStrip>
        ) : null}

        {session.interrupted_at && !session.sleeping ? (
          <InterruptedState daemonId={daemonId} session={session} compact={hasConversation && !keptGone} gone={keptGone} />
        ) : null}

        {session.archived_at && !screen && !hasConversation && !session.offline ? (
          // Archived with no conversation kept: it never had one. Said, not left blank.
          <div className="flex-1 p-4">
            <EmptyState icon={<MessagesSquare />} title="No conversation yet">
              Nothing was said in this session.
            </EmptyState>
          </div>
        ) : null}

        {session.offline ? (
          <div className="flex-1 p-4">
            <EmptyState icon={<Unplug />} title={`${session.node ?? 'Its computer'} is offline`}>
              This is how it was when it was last connected. It comes back here, live, when that computer is on again.
            </EmptyState>
          </div>
        ) : null}

        <div ref={views} className={hidden ? 'hidden' : 'flex min-h-0 min-w-0 flex-1 flex-col'}>
          <CodeActionContext.Provider value={runAsCommand}>
            {viewsReady ? (
              <Pager
                className="flex-1"
                label="Session views"
                index={both && view === 'terminal' ? 1 : 0}
                onIndexChange={(page) => both && setView(page === 1 ? 'terminal' : 'conversation')}
                pastStart={pullDrawer ?? undefined}
              >
                {hasConversation ? (
                  <>
                    {conversation.error && !keptGone ? <Banner tone="error">{conversation.error.message}</Banner> : null}
                    <ConversationView
                      sessionName={session.name}
                      items={shownConversation}
                      focus={jump ?? undefined}
                      earlier={earlier.data && jump !== null && !inLatest ? clearJump : undefined}
                      onNearStart={earlier.data && jump !== null && !inLatest ? undefined : older.load}
                      loadingEarlier={older.loading}
                      pending={outgoing.pending}
                      onDismiss={outgoing.dismiss}
                      onResend={resend}
                      onReply={writable ? reply : undefined}
                      waiting={waitingNote(session)}
                      onSendAgain={writable ? reply : undefined}
                      queued={{ note: now.note, action: nowAction, detail: nowLine }}
                      source={{ daemonId, sessionId: session.id }}
                      working={session.state === 'busy'}
                      goal={session.goal}
                      backgroundTasks={session.background_tasks}
                      streamingReply={streamingReply}
                      scrollKey={canPinTab ? key : undefined}
                      onOpenFile={(target) => openPreviewFile(key, target)}
                      loaded={conversation.data !== undefined && conversation.error === null} // an error: its banner alone
                      onShowTerminal={screen ? () => setView('terminal') : undefined} // remembered, as the switch's
                    />
                  </>
                ) : null}
                {screen ? (
                  <>
                    {terminal.error ? <Banner tone="error">{terminal.error.message}</Banner> : null}
                    {session.alt_screen && hasConversation ? (
                      // A full-screen agent (Claude Code's fullscreen TUI) leaves tmux no scrollback to scroll.
                      <HeaderStrip icon={<History />} action="Show" onClick={() => setView('conversation')}>
                        Full-screen app: earlier output is in the conversation
                      </HeaderStrip>
                    ) : null}
                    <TerminalView
                      ansi={terminal.ansi}
                      stale={terminal.stale}
                      fontSize={terminal.fontSize}
                      onNeedMore={terminal.loadMore}
                      loadingMore={terminal.loadingMore}
                      onFit={terminal.fit ? terminal.onFit : undefined}
                      onFitRequest={() => setFit(session.id, true)}
                      scrollKey={canPinTab ? key : undefined}
                    />
                  </>
                ) : null}
              </Pager>
            ) : (
              <div className="flex-1" />
            )}
          </CodeActionContext.Provider>
        </div>

        {/* What is read aloud (Play, Live's Read aloud) floats above the footer. */}
        <ReadAloudDock />

        {docked && !aside ? (
          <DockedPrompt
            key={promptId} // each prompt its own: its digits armed anew
            daemonId={daemonId}
            session={session}
            pending={prompt}
            agent={runtimeLabel(session)}
            onReply={writable ? () => setAsideFor(promptId) : undefined}
          />
        ) : null}
        {aside ? <AsideLine session={session} pending={prompt} agent={runtimeLabel(session)} onBack={() => setAsideFor(null)} /> : null}

        {writable || canSideChat ? (
          /* Select what the agent wrote, then Reply: it waits above the message box as a quote. */
          <SelectionAction
            within={views}
            label={writable ? 'Reply' : undefined}
            icon={writable ? Reply : undefined}
            onAction={writable ? (text) => addQuote(draftKey(daemonId, session.id), text) : undefined}
            more={[
              canSideChat
                ? {
                    label: 'Side chat',
                    icon: MessageSquarePlus,
                    onAction: (text) => openSideChat(canSideChat || key, quoteOf(text) || text.trim()),
                  }
                : null,
              writable && liveOn && dictation.available
                ? { label: 'Add to dictionary', icon: BookPlus, onAction: setDictionaryWord }
                : null,
            ]}
          />
        ) : null}

        {writable ? (
          <FooterBar
            className={coversComposer ? 'hidden' : undefined}
            onFocus={() => setComposerFocused(true)}
            onBlur={(e) => !e.currentTarget.contains(e.relatedTarget) && setComposerFocused(false)}
          >
            {dictation.error ? (
              <Banner tone="error" aligned>
                {dictation.error}
              </Banner>
            ) : null}
            {dictation.available ? (
              <LiveBar daemonId={daemonId} sessionId={session.id} reply={session.last_message} name={session.name} />
            ) : null}
            <UnansweredNotice session={session} onRetry={writable ? reply : undefined} />
            {dictionaryWord !== null ? (
              <DictionaryQuickAdd daemonId={daemonId} word={dictionaryWord} onClose={() => setDictionaryWord(null)} />
            ) : null}
            <InputBar
              daemonId={daemonId}
              sessionId={session.id}
              keys={session.capabilities.keys}
              images={session.capabilities.images}
              key={textDialog?.rule}
              textDialog={textDialog}
              track={textDialog || session.sleeping ? undefined : outgoing.track} // a code typed into a dialog is never shown as a message
              suggestion={dialogShown ? null : session.suggestion}
              keySends={!liveOn || !liveBusyNow} // Live busy with speech: ⌘↵ sends that; idle: it takes the suggestion
              chips={
                // Only while one shows (Live on; a message queued, not shown under its message): the box is two rows then.
                liveChip || nowChip ? (
                  <>
                    {liveChip ? <LiveChip /> : null}
                    {nowChip ? <SendNowChip now={now} short={phone} /> : null}
                  </>
                ) : null
              }
              above={
                <>
                  {!queuedShown && now.note ? (
                    <Banner tone="warning" aligned>
                      {now.note}
                    </Banner>
                  ) : null}
                  <UnsentNotice daemonId={daemonId} session={session} writable={writable} />
                </>
              }
              extra={
                dictation.available ? (
                  <>
                    <MicButton dictation={dictation} />
                    <LiveButton />
                  </>
                ) : null
              }
              cover={
                session.fresh_start ? (
                  <StartingFresh session={session} />
                ) : !textDialog && dictation.active ? (
                  <VoiceBar dictation={dictation} />
                ) : null
              }
              mention={textDialog ? undefined : mention}
              commands={commands}
              guard={guardKey}
              promptKeys={inTerminal && writable ? promptId : null}
              promptDigits={!!session.capabilities.digits_pick} // its runtime's dialogs pick by number
              note={composerNote(session)}
              noteAction={<ContinueLink daemonId={daemonId} session={session} />}
            />
          </FooterBar>
        ) : null}
      </Pane>
      <FilePreviewDialog daemonId={daemonId} sessionId={session.id} path={previewPath} onClose={() => closePreviewFile(key)} />
      <SideChatPanel daemonId={daemonId} sessionId={session.id} sessionKey={canSideChat || key} enabled={!!canSideChat} />
    </div>
  )
}
