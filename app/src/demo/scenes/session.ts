import type { ConversationItem, Session } from '@/lib/api/types'
import { wholeSession } from '@/fixtures/session'

/** The simulated daemon: a hub ("build-box") with one more computer joined to it. */
export const DEMO_DAEMON = { id: 'demo', name: 'build-box', url: 'https://daemon.demo.invalid', token: 'demo' }
export const NODE = 'laptop'
export const HOME = '/home/dev'

const started = Date.now()
/** A time `minutes` before the demo was opened. */
export const ago = (minutes: number) => new Date(started - minutes * 60_000).toISOString()

/** A session as the daemon lists it: a whole session (`wholeSession`), on the demo's hub, started 95 minutes
 *  before the demo was opened and changed 2 minutes before. */
export function demoSession(fields: Pick<Session, 'id' | 'name' | 'cwd'> & Partial<Session>): Session {
  return wholeSession({ machine: DEMO_DAEMON.name, created_at: ago(95), updated_at: ago(2), ...fields })
}

type ItemFields = Omit<ConversationItem, 'seq' | 'kind' | 'actions' | 'images' | 'media'> & Partial<ConversationItem>
const item = (kind: ConversationItem['kind']) => (seq: number, fields: ItemFields) =>
  ({ seq, kind, actions: [], images: [], media: [], ...fields }) as ConversationItem

export const prompt = item('prompt')
export const reply = item('reply')
export const tool = item('tool')
export const nextStep = item('next_step')

/** How any session answers a message: honestly, since nothing runs here. */
export const DEMO_ANSWER =
  'This is the demo, so nothing runs here. On your own machine this message goes to the agent in its terminal, as if you had typed it there.'

/** Who a teammate's task is from, as the daemon names a sender: its session's name, role and id. */
export interface Sender {
  name: string
  role: string
  id: string
}

/** A teammate's task as the daemon gives it: muxtower's head on the text (`[muxtower task from …]`), and who
 *  it is from in `team`, as the daemon reads that head (`teams/heads.py`). */
export function teamTask(seq: number, from: Sender, fields: ItemFields & { text: string }): ConversationItem {
  const head = `[muxtower task from ${from.name} (${from.role}) · ${from.id}] `
  return prompt(seq, {
    ...fields,
    text: head + fields.text,
    team: { via: 'task', name: from.name, role: from.role, session_id: from.id, body_at: head.length },
  })
}
