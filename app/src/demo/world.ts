import { listingFrom } from '@/lib/api/listing'
import { isSlashCommand } from '@/lib/slash-command'
import type { ConversationItem, PendingAction, ServerFrame, Session, TeamTask } from '@/lib/api/types'
import { type Line, WIDTH, render } from './scenes/terminal'
import { asksOf } from './triggers'

/** One moment of a scripted story: after `after` ms, the session changes, the screen gains lines (and a
 *  new footer: the prompt box, a dialog, a spinner) and the conversation gains or updates items. */
export interface Step {
  after: number
  session?: Partial<Session>
  add?: Line[]
  footer?: Line[]
  items?: ConversationItem[]
}

/** A simulated session: what it starts as, and how it answers what the reader does. */
export interface Scene {
  session: Session
  history: Line[]
  footer: Line[]
  items: ConversationItem[]
  /** A message typed into its input box and not sent (`session.unsent`): its text, and the footer once it went. */
  unsent?: { text: string; sent: Line[] }
  /** Played as soon as the demo opens: an agent already at work. */
  start?: Step[]
  approve?: (option: string) => Step[]
  deny?: () => Step[]
  reply?: (text: string) => Step[]
  /** Work teammates sent it, or it sent them (the Team dialog). */
  tasks?: TeamTask[]
  /** What it is once started again: one a restart interrupted (`session.interrupted_at`), or one archived
   *  and resumed. */
  resumed?: Partial<Session>
}

type Listener = (frame: ServerFrame) => void
type Schedule = (run: () => void, ms: number) => void

const ATTENTION = new Set(['needs_permission', 'needs_answer', 'needs_trust', 'plan_review', 'error'])
const SCREEN_LINES = 600
/** The widths a pane can be sized to here: what a phone or a wide window asks for, within reason. */
const MIN_COLS = 24
const MAX_COLS = 160

/**
 * The demo daemon's state: the sessions, their screens and conversations. Changes go out as the same
 * frames a daemon's `/v1/stream` sends; HTTP reads (`server.ts`) see the same state.
 */
export class World {
  private readonly scenes = new Map<string, Scene>()
  private readonly listeners = new Set<Listener>()
  /** Each pane's width, once a screen sized it (`WIDTH` until then). */
  private readonly widths = new Map<string, number>()
  private readonly schedule: Schedule
  /** The owner's label for each machine, by its name (`nodes/labels.py`), shown in place of it. */
  private readonly labels = new Map<string, string>()

  constructor(scenes: Scene[], schedule: Schedule = (run, ms) => void setTimeout(run, ms)) {
    for (const scene of scenes) {
      const { session, history, footer, items } = scene
      this.scenes.set(session.id, { ...scene, session: { ...session }, history: [...history], footer: [...footer], items: [...items] })
    }
    this.schedule = schedule
    for (const scene of scenes) if (scene.start) this.play(scene.session.id, scene.start)
  }

  sessions(): Session[] {
    return [...this.scenes.values()].map((s) => this.listed(s.session))
  }

  session(id: string): Session | undefined {
    const scene = this.scenes.get(id)
    return scene && this.listed(scene.session)
  }

  /** As the hub lists it: a trigger its agent made waiting for the owner's approval named, and whether it needs
   *  the owner (its prompt, or such a trigger). */
  private listed(session: Session): Session {
    const asks = asksOf(this, session.id)
    const machine_label = this.machineLabel(session.machine)
    return Object.assign(session, { trigger_approvals: asks, needs_you: session.needs_attention || asks.length > 0, machine_label })
  }

  machineLabel(machine: string | null | undefined): string | null {
    return (machine && this.labels.get(machine)) || null
  }

  /** Labels a machine (null, or its name: none), and the lists are sent again, as a hub does. */
  labelMachine(machine: string, label: string | null) {
    if (label && label !== machine) this.labels.set(machine, label)
    else this.labels.delete(machine)
    this.sessionsChanged()
  }

  /** Something the lists show changed outside a scene (a trigger decided): they are sent again. */
  sessionsChanged() {
    this.emit({ type: 'sessions', sessions: this.sessions() })
  }

  tasks(id: string): TeamTask[] {
    return this.scenes.get(id)?.tasks ?? []
  }

  screen(id: string): string | null {
    const scene = this.scenes.get(id)
    if (!scene?.session.capabilities.screen) return null
    const width = this.widths.get(id) ?? WIDTH
    return render([...scene.history, '', ...scene.footer], width)
      .slice(-SCREEN_LINES)
      .join('\n')
  }

  /** Sizes the session's pane to `cols` (null: back to the default), and the agent redraws at that width.
   *  False for a session without a pane. */
  resize(id: string, cols: number | null): boolean {
    if (!this.scenes.get(id)?.session.capabilities.screen) return false
    const width = cols === null ? WIDTH : Math.max(MIN_COLS, Math.min(MAX_COLS, Math.floor(cols)))
    if (width === (this.widths.get(id) ?? WIDTH)) return true
    this.widths.set(id, width)
    this.emit({ type: 'screen', session_id: id, ansi: this.screen(id) ?? '' })
    return true
  }

  items(id: string): ConversationItem[] {
    return this.scenes.get(id)?.items ?? []
  }

  listen(listener: Listener): () => void {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  /** Picks an option of what the session asks (default: the recommended one); null when it asks nothing. */
  approve(id: string, option: string | null): { option: string; pending: PendingAction } | null {
    const scene = this.scenes.get(id)
    const pending = scene?.session.pending
    if (!scene || !pending) return null
    const picked = option ?? pending.recommended ?? pending.options?.[0]?.key ?? '1'
    this.play(id, scene.approve?.(picked) ?? [])
    return { option: picked, pending }
  }

  deny(id: string): PendingAction | null {
    const scene = this.scenes.get(id)
    const pending = scene?.session.pending
    if (!scene || !pending) return null
    this.play(id, scene.deny?.() ?? [{ after: 0, session: { state: 'idle', pending: null } }])
    return pending
  }

  /** Text sent with Enter is a message to the agent; keys and unsent text change nothing here. */
  input(id: string, text: string | null, enter: boolean) {
    const scene = this.scenes.get(id)
    // At work with its queue in use (the demo's `?queued`): what is sent waits there, as with a working agent.
    if (scene?.session.queue === 'ready') return
    // A slash command runs in the agent's CLI and leaves nothing in its conversation, as a local command of
    // Claude Code's (recorded as no prompt) or any of Codex's (not recorded).
    if (text && isSlashCommand(text)) return
    if (scene && text?.trim() && enter) this.play(id, scene.reply?.(text.trim()) ?? [])
  }

  /** A task arrives (from a trigger, `from_id` null): delivered as a prompt at once, or held while the
   *  session waits on the owner or is at work, as the hub's task loop would. Its status. */
  deliver(id: string, text: string, fromLabel: string): 'delivered' | 'held' | null {
    const scene = this.scenes.get(id)
    if (!scene || scene.session.archived_at) return null
    const waiting = scene.session.needs_attention || scene.session.state === 'busy'
    const at = new Date().toISOString()
    const ids = this.sessions().flatMap((s) => this.tasks(s.id).map((t) => t.id))
    scene.tasks = [
      {
        id: Math.max(1000, ...ids) + 1, at, from_id: null, from_label: fromLabel, to_id: id, text,
        status: waiting ? 'held' : 'delivered', delivered_at: waiting ? null : at,
      }, // prettier-ignore
      ...(scene.tasks ?? []),
    ]
    if (!waiting) this.input(id, text, true)
    return waiting ? 'held' : 'delivered'
  }

  /** The owner's answer to a message typed but not sent: Send (Enter) sends it, else it stays in the box. False when
   *  none waits. */
  resolveUnsent(id: string, send: boolean): boolean {
    const scene = this.scenes.get(id)
    if (!scene?.session.unsent || !scene.unsent) return false
    const { text, sent } = scene.unsent
    this.apply(id, { after: 0, session: { unsent: null }, ...(send ? { footer: sent } : {}) }, false)
    if (send) this.input(id, text, true)
    return true
  }

  /** Marks set by the reader (read, hidden, pinned, archived, renamed). */
  mark(id: string, patch: Partial<Session>) {
    if (!this.scenes.has(id)) return false
    this.apply(id, { after: 0, session: patch }, false)
    return true
  }

  /** Starts interrupted sessions again (`POST /v1/recovery`); those that are not are skipped. */
  recover(ids: string[]): Session[] {
    const started = ids.filter((id) => this.scenes.get(id)?.session.interrupted_at)
    for (const id of started) this.apply(id, { after: 0, session: this.scenes.get(id)!.resumed ?? { interrupted_at: null } }, false)
    return started.map((id) => this.scenes.get(id)!.session)
  }

  /** Starts an archived session again as itself (`POST …/resume`): out of Archived, live, where it left off. */
  resume(id: string) {
    const scene = this.scenes.get(id)
    if (!scene) return
    const now = new Date().toISOString()
    this.apply(id, { after: 0, session: { ...scene.resumed, archived_at: null, resume_blocked: null, updated_at: now } }, false)
  }

  /** A session more, as a scene with nothing played yet (the site's clip recorder stages its own cast). */
  add(scene: Scene) {
    this.scenes.set(scene.session.id, { ...scene, session: { ...scene.session }, items: [...scene.items] })
    this.emit({ type: 'sessions', sessions: this.sessions() })
  }

  remove(id: string) {
    if (!this.scenes.delete(id)) return false
    this.emit({ type: 'sessions', sessions: this.sessions() })
    return true
  }

  /** Gives a session other earlier work, before anyone has opened it (the site's clip recorder). */
  setItems(id: string, items: ConversationItem[]) {
    const scene = this.scenes.get(id)
    if (scene) scene.items = [...items]
  }

  /** How a session answers what it is sent from now on (the site's clip recorder). */
  setReply(id: string, steps: Step[]) {
    const scene = this.scenes.get(id)
    if (scene) scene.reply = () => steps
  }

  /** Plays steps on a session as its scene's `start` does (also the site's clip recorder, `install.ts`). */
  play(id: string, steps: Step[]) {
    let at = 0
    for (const step of steps) {
      at += step.after
      // What happens at once (the request answered, the dialog gone) is there before the reply.
      if (at === 0) this.apply(id, step)
      else this.schedule(() => this.apply(id, step), at)
    }
  }

  private apply(id: string, step: Step, touched = true) {
    const scene = this.scenes.get(id)
    if (!scene) return
    if (step.session) {
      const session = { ...scene.session, ...step.session }
      session.needs_attention = ATTENTION.has(session.state)
      session.listing = listingFrom(session)
      if (touched) session.updated_at = new Date().toISOString()
      scene.session = session
      this.emit({ type: 'sessions', sessions: this.sessions() })
    }
    if (step.add || step.footer) {
      scene.history.push(...(step.add ?? []))
      if (step.footer) scene.footer = step.footer
      this.emit({ type: 'screen', session_id: id, ansi: this.screen(id) ?? '' })
    }
    if (step.items?.length) {
      const bySeq = new Map(scene.items.map((item) => [item.seq, item]))
      for (const item of step.items) bySeq.set(item.seq, item)
      scene.items = [...bySeq.values()].sort((a, b) => a.seq - b.seq)
      this.emit({ type: 'conversation', session_id: id, items: step.items })
    }
  }

  private emit(frame: ServerFrame) {
    for (const listener of this.listeners) listener(frame)
  }
}
