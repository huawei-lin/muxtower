import type { ConversationItem, Session, TeamTask } from '@/lib/api/types'
import { draftBox } from '@/features/terminal/draft-box'
import { useLive } from '@/features/voice/live/engine'
import { publishLevel } from '@/features/voice/live/level'
import { useSpeech } from '@/features/voice/live/speech'
import type { Heard } from '@/features/voice/live/pipeline'
import { useDaemonsStore } from '@/lib/daemons/store'
import { extraDaemons } from './connection'
import { scenes } from './scenes'
import { crowd } from './scenes/crowd'
import { DEMO_DAEMON, NODE, demoSession } from './scenes/session'
import { respond } from './server'
import { DemoSocket } from './socket'
import { promptKnob } from './prompt-knob'
import { allowWaiting } from './pairing'
import { installUploads } from './upload'
import { type Step, World } from './world'

/** Where the demo's second computer answers itself (direct fallback, `?hub=down`). */
export const DIRECT_URL = 'https://laptop.demo.invalid'

/** `?<knob>=<session id>`: that session has these fields (a state the demo's story does not reach, e2e). */
const SESSION_KNOBS: Record<string, Partial<Session>> = {
  // Runs a full-screen app (Claude Code's fullscreen TUI), so its terminal shows the strip that says where
  // earlier output is (the header grid's strips).
  fullscreen: { alt_screen: true },
  // Working, with a message waiting in its queue, ready to be sent in now (Send now over its message box, and
  // under a message sent to it meanwhile: small buttons' hit boxes).
  queued: { state: 'busy', needs_attention: false, pending: null, queue: 'ready' },
  // The owner opened its agent's own panel (Claude Code's /config): idle, asking nothing, a line that says so
  // with Esc to close it.
  panel: {
    state: 'idle',
    needs_attention: false,
    needs_you: false,
    pending: { state: 'idle', kind: 'panel', detail: null, tool_name: null, recommended: null, questions: [], options: [] },
  },
}

const knobFields = (query: URLSearchParams, id: string): Partial<Session> => {
  const prompt = promptKnob(query)
  return Object.assign(
    {},
    ...Object.entries(SESSION_KNOBS).map(([knob, fields]) => (query.get(knob) === id ? fields : {})),
    prompt?.id === id && !query.has('later') ? prompt.fields : {},
  )
}

/**
 * Points the app at the simulated daemon: requests and the stream socket for its address are answered
 * in this page (everything else goes out as usual), and it is the one paired daemon. The app itself is
 * unchanged: this sits where the network would be, as the tests' MSW handlers do. With `?hub=down` the
 * hub's machine is restarting, and the laptop answers at its own address, as a hub's node does then.
 */
export function installDemo() {
  // The clip recorder can hold the demo's own story (its scenes' timed steps), so that only it moves things.
  let held = false
  // `?sessions=<n>`: made-up sessions added until the hub lists n (measuring the list at size, e2e).
  // `?long=<n>`: the launch conversation grown to n items over 20 days (how a long one opens, e2e).
  const query = new URLSearchParams(location.search)
  const cast = scenes(Number(query.get('long') ?? 0)).map((s) => ({ ...s, session: { ...s.session, ...knobFields(query, s.session.id) } }))
  const listed = cast.filter((s) => !s.session.archived_at).length
  const total = Number(new URLSearchParams(location.search).get('sessions') ?? 0)
  const world = new World([...cast, ...crowd(listed, total)], (run, ms) => void setTimeout(() => held || run(), ms))
  const origin = new URL(DEMO_DAEMON.url).origin
  const at = (url: string, place: string) => new URL(url).origin.replace(/^ws/, 'http') === place
  const hubDown = new URLSearchParams(location.search).get('hub') === 'down'
  // `?fail=input`: every message sent fails on its way, as while the hub restarts (the rest answers).
  const inputFails = new URLSearchParams(location.search).get('fail') === 'input'
  const failing = (request: Request) => inputFails && request.method === 'POST' && request.url.endsWith('/input')
  // `?latency=<ms>`: every answer that long in coming, as over a real connection (measuring, e2e).
  const latency = Number(new URLSearchParams(location.search).get('latency') ?? 0)
  const later = <T>(answer: () => Promise<T>) => (latency > 0 ? new Promise<T>((r) => setTimeout(() => r(answer()), latency)) : answer())

  // `?prompt=<kind>&later=<id>`: `window.muxtowerAsk()` brings that session that prompt now (`promptKnob`).
  const asked = promptKnob(query)
  const askedLater = query.get('later')
  if (asked && askedLater) Object.assign(window, { muxtowerAsk: () => world.mark(askedLater, asked.fields) })

  // `?restart`: `window.muxtowerRestart(ms)` restarts the hub: its sockets close, and for `ms` it knows no
  // session yet (a conversation read or subscribed to is refused), as just after a real restart (e2e).
  let forgetUntil = 0
  const forgets = () => Date.now() < forgetUntil
  const sockets = new Set<DemoSocket>()
  if (query.has('restart'))
    Object.assign(window, {
      muxtowerRestart: (ms: number) => {
        forgetUntil = Date.now() + ms
        for (const socket of sockets) socket.close()
        sockets.clear()
      },
      // Still restarting, and whether the app has connected again meanwhile.
      muxtowerRestarting: () => ({ restarting: forgets(), connected: sockets.size > 0 }),
    })
  const forgotten = (request: Request) => forgets() && new URL(request.url).pathname.endsWith('/conversation')

  // `?paths`: a daemon more for each way of being reached (Settings › This device, e2e).
  const extra = extraDaemons(query.get('paths'))

  const fetchOut = globalThis.fetch.bind(globalThis)
  globalThis.fetch = (input, init) => {
    const request = new Request(input, init)
    if (at(request.url, origin) && forgotten(request)) return Promise.resolve(Response.json({ detail: 'no such session' }, { status: 404 }))
    if (at(request.url, origin) && failing(request)) return Promise.reject(new TypeError('Failed to fetch'))
    if (at(request.url, origin)) return hubDown ? Promise.reject(new TypeError('Failed to fetch')) : later(() => respond(world, request))
    if (at(request.url, DIRECT_URL)) return respondAsNode(world, request)
    return extra.respond(request) ?? fetchOut(input, init)
  }

  // Uploads (XMLHttpRequest, for their progress) to the demo daemon: answered here too.
  installUploads(world, (url) => !hubDown && at(new URL(url, location.href).href, origin))

  const SocketOut = globalThis.WebSocket
  function DemoWebSocket(url: string | URL, protocols?: string | string[]) {
    const to = String(url)
    if ((at(to, origin) && hubDown) || at(to, DIRECT_URL) || extra.daemons.some((d) => at(to, d.url)))
      return new SocketOut('wss://nowhere.invalid') // polled instead
    if (!at(to, origin)) return new SocketOut(url, protocols)
    const socket = new DemoSocket(world, latency, forgets)
    sockets.add(socket)
    return socket
  }
  Object.assign(DemoWebSocket, { CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3 })
  globalThis.WebSocket = DemoWebSocket as unknown as typeof WebSocket

  // The site's clip recorder (site/clips) scripts the story through this; only with `?clip` in the URL.
  if (new URLSearchParams(location.search).has('clip')) {
    Object.assign(window, {
      muxtowerClip: {
        hold: () => void (held = true),
        // Its own cast: sessions added (a demo session with these fields) and the demo's own removed.
        add: (fields: Parameters<typeof demoSession>[0], tasks?: TeamTask[]) =>
          world.add({ session: demoSession(fields), history: [], footer: [], items: [], tasks }),
        remove: (id: string) => world.remove(id),
        // A change that keeps the session's place in the list (its time stays): rows that stay put.
        mark: (id: string, patch: Partial<Session>) => world.mark(id, patch),
        play: (id: string, steps: Step[]) => world.play(id, steps),
        setItems: (id: string, items: ConversationItem[]) => world.setItems(id, items),
        setReply: (id: string, steps: Step[]) => world.setReply(id, steps),
        sessions: () => world.sessions(),
        // Live mode as the recorder tells it: what it is doing, and what it heard (no microphone, no ASR).
        live: (state: Partial<ReturnType<typeof useLive.getState>>) => useLive.setState(state),
        heard: (event: Heard) => useLive.setState({ heard: { event, at: Date.now() } }),
        // The microphone's loudness (RMS) for Live's wave, as the VAD's frames would hand it over.
        level: (rms: number) => publishLevel(rms),
        // Read aloud speaking (or not): Live's microphone is not listened to meanwhile.
        speaking: (on: boolean) => useSpeech.setState({ speaking: on }),
        land: (sessionId: string, text: string) => draftBox.append({ daemonId: DEMO_DAEMON.id, sessionId }, text),
        send: (sessionId: string) => draftBox.send({ daemonId: DEMO_DAEMON.id, sessionId }),
      },
    })
  }

  // `?unpaired`: this browser is not paired yet: the page a daemon shows it (pairing by request), waiting until
  // `window.muxtowerAllowPairing()`, as a phone's Allow, lets it in (e2e).
  const unpaired = query.has('unpaired')
  if (unpaired) Object.assign(window, { muxtowerAllowPairing: () => allowWaiting(world) })

  const laptop = { id: `${DEMO_DAEMON.id}~${NODE}`, name: NODE, url: DIRECT_URL, token: 'demo-direct', via: DEMO_DAEMON.id, node: NODE }
  const hub = { ...DEMO_DAEMON, streamAuth: 'subprotocol' as const, ...(unpaired ? { token: null } : {}) }
  useDaemonsStore.setState({ daemons: [hub, ...(hubDown ? [laptop] : []), ...extra.daemons] })
}

type Listed = { id: string; node?: string | null }

/** The laptop as it answers at its own address: its own sessions, under its own ids. */
async function respondAsNode(world: World, request: Request): Promise<Response> {
  const url = new URL(request.url)
  const prefix = `${NODE}~`
  const path = url.pathname.replace(/^\/v1\/sessions\/([^/]+)/, (_, id: string) => `/v1/sessions/${prefix}${id}`)
  const body = request.method === 'GET' ? undefined : await request.text()
  const asHub = new Request(new URL(path + url.search, DEMO_DAEMON.url), { method: request.method, headers: request.headers, body })
  const answer = await respond(world, asHub)
  if (url.pathname !== '/v1/sessions' && !/^\/v1\/sessions\/[^/]+$/.test(url.pathname)) return answer
  const own = (s: Listed) => ({ ...s, id: s.id.replace(prefix, ''), node: null })
  const data = (await answer.json()) as Listed | Listed[]
  const listed = Array.isArray(data) ? data.filter((s) => s.node === NODE).map(own) : own(data)
  return new Response(JSON.stringify(listed), { status: answer.status, headers: { 'Content-Type': 'application/json' } })
}
