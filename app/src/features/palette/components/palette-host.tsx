import { APP_LAYOUT } from '@/features/settings/model/app-layout'
import { useMatch, useNavigate } from '@tanstack/react-router'
import { chordMatches, overlayOpen, paletteKeys, SHORTCUTS } from '@/lib/shortcuts'
import { useEffect, useMemo, useState } from 'react'
import { CommandPalette, type PaletteItem, type PaletteSection } from '@/components/ui/command-palette'
import { ink, look } from '@/components/ui/intents'
import { ProjectTag } from '@/components/ui/project-hue'
import { StatusIcon } from '@/components/ui/status-icon'
import { useProjectHue } from '@/features/sessions/api/use-project-colours'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import { SessionActions, type SessionAction } from '@/features/sessions/components/session-actions'
import { belongingsOf, type Belonging } from '@/features/sessions/model/belongs'
import { useChipGroupsState } from '@/features/sessions/api/use-chip-groups'
import { chipMembers } from '@/features/sessions/model/chip-groups'
import { entryKey, isAssistant, machineShown, roleNameOf, type SessionEntry } from '@/features/sessions/model/facets'
import { presetForQuery, presetForSession } from '@/features/sessions/model/new-here'
import { parseListSearch, toQuery, type ListSearch } from '@/features/sessions/model/search'
import { shownView, useListPrefs, useNewSessionRequest, useSessionViews } from '@/features/sessions/store'
import { usePairedDaemons } from '@/lib/daemons/store'
import { toggleLive } from '@/features/voice/live/engine'
import { LAYOUT_LABEL, layoutsFor, useLayoutPrefs } from '@/lib/layout-prefs'
import { SIDEBAR_QUERY, SPLIT_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useAttachPickers } from '@/lib/attach-picker'
import { useNodeNames } from '@/lib/daemons/use-nodes'
import { ago } from '@/lib/time'
import type { Session } from '@/lib/api/types'
import { matchCommands, paletteSessions, type Command } from '../model/palette'
import { useTextSearch, type SearchHit } from '../api/use-text-search'
import { useJump } from '@/features/conversation/jump'
import { usePalette, useRecentSessions, useShortcutSheet } from '../store'
import { ShortcutSheet } from './shortcut-sheet'
import { needsYou } from '@/lib/needs-you'

export const PALETTE_KEYS = paletteKeys('palette')

const editable = (el: Element | null) => el instanceof HTMLElement && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))

/** Cmd+K (Ctrl+K off a Mac) anywhere opens the palette, or closes it; "/" too, outside a text field and a
 *  dialog. Cmd+F stays the browser's find. */
export function paletteKey(e: KeyboardEvent): boolean {
  const k = chordMatches(SHORTCUTS.palette.keys[0], e)
  const slash = e.key === '/' && !e.metaKey && !e.ctrlKey && !e.altKey && !editable(document.activeElement) && !overlayOpen()
  return k || slash
}

/** The command palette over every page: sessions of every daemon by what they are called and where, and
 *  commands, some on the session in front. Its commands on that session are the session's own actions
 *  (`SessionActions`), so they open the same dialogs. */
export function PaletteHost() {
  // The open session's key only: drawn again when it changes, not at each step of a navigation.
  const openKey = useMatch({
    from: '/_sessions/d/$daemonId/s/$sessionId',
    shouldThrow: false,
    select: (m) => entryKey(m.params.daemonId, m.params.sessionId),
  })
  const { entries } = useSessionEntries()
  const current = openKey ? entries.find((e) => e.key === openKey) : undefined
  const note = useRecentSessions((s) => s.note)
  useEffect(() => {
    if (current) note(current.key)
  }, [current?.key]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!paletteKey(e)) return
      e.preventDefault()
      const { open, setOpen } = usePalette.getState()
      setOpen(!open)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  // The palette (and the open session's actions it offers) is made when first opened, not with every page:
  // closed, it showed nothing, yet drew again with every change to any session. Kept after, for its close.
  const open = usePalette((s) => s.open)
  const [made, setMade] = useState(open)
  if (open && !made) setMade(true)
  return (
    <>
      <ShortcutSheet />
      {!made ? null : current ? (
        <SessionActions daemonId={current.daemon.id} session={current.session} open>
          {(actions) => <Palette entries={entries} current={current} actions={actions} />}
        </SessionActions>
      ) : (
        <Palette entries={entries} />
      )}
    </>
  )
}

const EMPTY_SEARCH: ListSearch = {}

function Palette({ entries, current, actions = [] }: { entries: SessionEntry[]; current?: SessionEntry; actions?: SessionAction[] }) {
  const { open, query, setOpen, setQuery } = usePalette()
  const recent = useRecentSessions((s) => s.keys)
  const navigate = useNavigate()
  const startNew = useNewSessionRequest((s) => s.start)
  const openSheet = useShortcutSheet((s) => s.setOpen)
  const layout = useLayoutPrefs((s) => s.layout)
  const setLayout = useLayoutPrefs((s) => s.setLayout)
  const toggleSessionOnly = useLayoutPrefs((s) => s.toggleSessionOnly)
  const layouts = layoutsFor({ dock: useMediaQuery(SIDEBAR_QUERY), split: useMediaQuery(SPLIT_QUERY) })
  const setView = useSessionViews((s) => s.setView)
  const chosenView = useSessionViews((s) => (current ? s.views[current.key] : undefined))
  const hub = usePairedDaemons()[0]
  const search =
    useMatch({
      strict: false,
      shouldThrow: false,
      select: (m) => parseListSearch(((m as { search?: Record<string, unknown> }).search ?? {}) as Record<string, unknown>),
      structuralSharing: true,
    }) ?? EMPTY_SEARCH
  const hasScope = Boolean(
    search.project || search.chip || search.folder || search.device || search.agent || search.account || search.source === 'Headless',
  )
  const nodes = useNodeNames(current?.daemon.id ?? (open && hasScope ? (hub?.id ?? '') : ''))
  const { groups: chipGroups } = useChipGroupsState()
  const group = useListPrefs((s) => s.group)
  const scopePreset = useMemo(() => {
    if (!hasScope) return null
    const scopeQuery = { ...toQuery(search, group), chip: chipMembers(search.chip, chipGroups) ?? undefined }
    return presetForQuery(entries, nodes, scopeQuery)
  }, [hasScope, entries, nodes, search, group, chipGroups])
  const sessions = useMemo(() => (open ? paletteSessions(entries, query, recent) : []), [open, entries, query, recent])
  const text = useTextSearch(query, open)
  const jump = useJump((s) => s.go)
  const byKey = useMemo(() => new Map(entries.map((e) => [e.key, e])), [entries])
  const places = belongingsOf(entries)
  // The session in front shows a message box: its file picker.
  const attachFile = useAttachPickers((s) => (current ? s.pickers[current.key] : undefined))

  const commands: Command[] = []
  commands.push({ id: 'new', label: 'New session…', run: () => startNew({ daemonId: '', node: null, cwd: '' }) })
  const here = current ? presetForSession(current.daemon.id, current.session, nodes) : null
  if (here) commands.push({ id: 'new-here', label: 'New session here', run: () => startNew(here) })
  if (
    scopePreset &&
    (!here ||
      scopePreset.preset.daemonId !== here.daemonId ||
      scopePreset.preset.node !== here.node ||
      scopePreset.preset.cwd !== here.cwd ||
      scopePreset.preset.project !== here.project ||
      Boolean(scopePreset.preset.runtime || scopePreset.preset.account || scopePreset.preset.headless))
  ) {
    commands.push({ id: 'new-scope', label: scopePreset.label, run: () => startNew(scopePreset.preset) })
  }
  if (current) {
    commands.push({ id: 'live', label: 'Toggle Live', keys: paletteKeys('live'), run: () => void toggleLive() })
    if (attachFile) commands.push({ id: 'attach', label: 'Attach a file…', run: attachFile })
  }
  // The layouts this screen can show (none on a phone), and Alt+F's: the session only, or back.
  if (layouts.length) {
    const back = layout === 'session'
    commands.push({
      id: 'session-only',
      label: back ? 'Leave Session only' : 'Session only',
      keys: paletteKeys('layout'),
      run: toggleSessionOnly,
    })
    for (const l of layouts) commands.push({ id: `layout-${l}`, label: `Layout: ${LAYOUT_LABEL[l]}`, run: () => setLayout(l) })
  }
  const action = (id: SessionAction['id'], label: (a: SessionAction) => string) => {
    const a = actions.find((x) => x.id === id && !x.disabled)
    if (a) commands.push({ id, label: label(a), run: a.run })
  }
  action('read', (a) => (a.label === 'Read' ? 'Mark read' : 'Mark unread'))
  action('archive', () => 'Archive this session')
  action('resume', (a) => `${a.label} this session`)
  action('team', () => 'Open Team')
  if (current) {
    const { screen, conversation } = current.session.capabilities
    if (screen && conversation) {
      const to = shownView(chosenView, { screen, conversation }) === 'conversation' ? 'terminal' : 'conversation'
      commands.push({ id: 'view', label: `Switch to the ${to}`, run: () => setView(current.key, to) })
    }
  }
  commands.push({ id: 'shortcuts', label: 'Keyboard shortcuts', keys: paletteKeys('cheatSheet'), run: () => openSheet(true) })
  commands.push({ id: 'settings', label: 'Open Settings', run: () => void navigate({ to: '/settings' }) })
  for (const c of APP_LAYOUT.categories)
    commands.push({
      id: `settings-${c.id}`,
      label: `Settings: ${c.title}`,
      run: () => void navigate({ to: '/settings/$category', params: { category: c.id } }),
    })

  const openSession = (e: SessionEntry) =>
    void navigate({ to: '/d/$daemonId/s/$sessionId', params: { daemonId: e.daemon.id, sessionId: e.session.id }, search: true })
  const sections: PaletteSection[] = [
    {
      id: 'sessions',
      label: query.trim() ? 'Sessions' : 'Recent and waiting',
      items: sessions.map((e): PaletteItem => ({
        id: e.key,
        label: e.session.name,
        children: <SessionItem session={e.session} place={places(e)} />,
        onSelect: () => openSession(e),
      })),
    },
    {
      id: 'text',
      label: 'In conversations',
      note: text.searching.length
        ? `searching${text.searching
            .filter((n) => n !== '…')
            .map((n) => ` ${n}`)
            .join(',')}…`
        : text.pending
          ? 'searching…'
          : undefined,
      items: text.hits.map((hit): PaletteItem => {
        const key = entryKey(text.hubId ?? '', hit.session_id)
        const entry = byKey.get(key)
        const said = hit.snippet.map((p) => p.text).join('')
        return {
          id: `hit:${hit.session_id}:${hit.seq}`,
          label: `${entry?.session.name ?? hit.session_id}: ${said}`,
          children: <HitItem hit={hit} name={entry?.session.name ?? hit.session_id} />,
          onSelect: () => {
            jump(key, hit.seq)
            void navigate({
              to: '/d/$daemonId/s/$sessionId',
              params: { daemonId: text.hubId ?? '', sessionId: hit.session_id },
              search: true,
            })
          },
        }
      }),
    },
    {
      id: 'commands',
      label: 'Commands',
      items: matchCommands(commands, query).map((c) => ({ id: `cmd:${c.id}`, label: c.label, keys: c.keys, onSelect: c.run })),
    },
  ]
  return (
    <CommandPalette
      open={open}
      onOpenChange={setOpen}
      query={query}
      onQueryChange={setQuery}
      sections={sections}
      label="Go to a session or a command"
      placeholder="Sessions, role:pm, project:…, or a command"
      empty="Nothing matches."
    />
  )
}

/** A place in a conversation that matched: who said it, in which session, when, and the words around the
 *  match, the match marked. */
function HitItem({ hit, name }: { hit: SearchHit; name: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <div className="flex items-baseline gap-2">
        <span className={`${look.tag} shrink-0`}>{hit.role === 'user' ? 'You' : 'Agent'}</span>
        <span className={`${ink.strong} min-w-0 flex-1 truncate`}>{name}</span>
        {hit.archived ? <span className={`${look.tag} shrink-0`}>Archived</span> : null}
        {hit.at ? <span className={`${ink.meta} ${ink.count} shrink-0`}>{ago(hit.at)}</span> : null}
      </div>
      <div className={`${ink.meta} line-clamp-2`}>
        {hit.snippet.map((part, i) =>
          part.match ? (
            <mark key={i} className={ink.match}>
              {part.text}
            </mark>
          ) : (
            <span key={i}>{part.text}</span>
          ),
        )}
      </div>
    </div>
  )
}

/** A session as the list shows it, in one line and a half: its state, name, its project as a tag in its
 *  colour, device, time; its role (and the folder or place, when it has no project). */
function SessionItem({ session, place }: { session: Session; place: Belonging }) {
  const project = place.kind === 'project' ? place.name : null
  const hue = useProjectHue(project)
  const where = [roleNameOf(session), project ? null : place.name].filter(Boolean).join(' · ')
  return (
    <div className="flex min-w-0 items-start gap-2">
      <StatusIcon state={session.state} assistant={isAssistant(session)} unread={session.unread} className="mt-0.5" />
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-2">
          <span className={`${session.unread || needsYou(session) ? ink.emphasis : ink.strong} min-w-0 flex-1 truncate`}>
            {session.name}
          </span>
          {session.archived_at ? <span className={`${look.tag} shrink-0`}>Archived</span> : null}
          {project ? (
            <ProjectTag hue={hue} data-tag="project" title={`Project: ${project}`} className="max-w-40 shrink truncate">
              {project}
            </ProjectTag>
          ) : null}
          <span className={`${look.tag} shrink-0`}>{machineShown(session) ?? '—'}</span>
          <span className={`${ink.meta} ${ink.count} shrink-0`}>{ago(session.updated_at)}</span>
        </div>
        {where ? <div className={`${ink.meta} truncate`}>{where}</div> : null}
      </div>
    </div>
  )
}
