/** The demo hub's slash commands (`/v1/slash-commands`): a few made-up ones sent before, kept for the visit;
 *  a slash command sent in the demo counts, as on a real hub. */
import type { SlashCommand } from '@/lib/api/types'

const STORES = new WeakMap<object, SlashCommand[]>()
const ago = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString()

function seeded(): SlashCommand[] {
  const made = (runtime: string, command: string, text: string, uses: number, hours: number): SlashCommand => ({
    runtime, command, text, uses, last_used: ago(hours),
  }) // prettier-ignore
  return [
    made('claude-code', 'compact', '/compact', 9, 3),
    made('claude-code', 'model', '/model opus', 5, 26),
    made('claude-code', 'review', '/review', 3, 50),
    made('claude-code', 'clear', '/clear', 3, 2),
    made('claude-code', 'context', '/context', 2, 30),
    made('claude-code', 'cost', '/cost', 1, 5), // once: not offered yet
    made('codex', 'status', '/status', 4, 8),
    made('codex', 'compact', '/compact', 2, 40),
  ]
}

function store(world: object): SlashCommand[] {
  let found = STORES.get(world)
  if (!found) STORES.set(world, (found = seeded()))
  return found
}

const COMMAND = /^\/([^\s/]+)(?:\s+([\s\S]*))?$/

const CANDIDATES = new WeakMap<object, Map<string, string>>()

/** The owner sent `text` to a session of `runtime`: counted if a slash command, as the daemon counts it. Its
 *  argument (up to 100 characters on one line) is offered only once the same full text was sent twice in a row
 *  among its sends with one; until then what it offers stays (the daemon keeps a digest, the demo the text). */
export function sentSlash(world: object, runtime: string, text: string) {
  const found = COMMAND.exec(text.trim())
  if (!found) return
  const command = found[1]!
  const argument = (found[2] ?? '').trim()
  const full = argument && argument.length <= 100 && !/[\r\n]/.test(argument) ? `/${command} ${argument}` : null
  const list = store(world)
  let candidates = CANDIDATES.get(world)
  if (!candidates) CANDIDATES.set(world, (candidates = new Map()))
  const key = `${runtime} ${command}`
  const last_used = new Date().toISOString()
  const was = list.find((c) => c.runtime === runtime && c.command === command)
  if (was) Object.assign(was, { uses: was.uses + 1, last_used, ...(full && candidates.get(key) === full ? { text: full } : {}) })
  else list.push({ runtime, command, text: `/${command}`, uses: 1, last_used })
  if (full) candidates.set(key, full)
}

export function slashRoute(world: object, method: string, pathname: string, url: URL): Response | null {
  const json = (data: unknown, status = 200) =>
    new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
  if (method === 'GET' && pathname === '/v1/slash-commands') {
    const runtime = url.searchParams.get('runtime') ?? ''
    const commands = store(world)
      .filter((c) => c.runtime === runtime && c.uses >= 2)
      .sort((a, b) => b.uses - a.uses || b.last_used.localeCompare(a.last_used))
    return json({ commands })
  }
  const one = method === 'DELETE' ? /^\/v1\/slash-commands\/([^/]+)\/([^/]+)$/.exec(pathname) : null
  if (!one) return null
  const [runtime, command] = [decodeURIComponent(one[1]!), decodeURIComponent(one[2]!)]
  const list = store(world)
  const at = list.findIndex((c) => c.runtime === runtime && c.command === command)
  if (at < 0) return json({ detail: 'not kept' }, 404)
  list.splice(at, 1)
  return new Response(null, { status: 204 })
}
