import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useLiveAudio } from './audio-prefs'
import { callAudio, liveChanged, phoneOS, openCallAudio, readAloudPath, useCallRoute, type CallAudioEnv } from './call-audio'
import { logMedia } from './media-log'

vi.mock('./media-log', async (actual) => ({ ...(await actual<typeof import('./media-log')>()), logMedia: vi.fn() }))

// Stand-ins for the browser's Web Audio, WebRTC and <audio>: what the loopback makes, connects and lets go.
// They prove the set-up and the teardown; that Android then plays it on the call path is not provable here.

class FakeTrack {
  readyState = 'live'
  stop() {
    this.readyState = 'ended'
  }
}
class FakeStream {
  readonly tracks: FakeTrack[]
  constructor(tracks: FakeTrack[]) {
    this.tracks = tracks
  }
  getTracks = () => this.tracks
  getAudioTracks = () => this.tracks
}
class FakeNode {
  connected = new Set<unknown>()
  connect(to: unknown) {
    this.connected.add(to)
    return to
  }
  disconnect() {
    this.connected.clear()
  }
}
class FakeSource extends FakeNode {
  buffer: unknown = null
  onended: (() => void) | null = null
  started = false
  stopped = false
  start() {
    this.started = true
    setTimeout(() => !this.stopped && this.onended?.(), 20) // a short piece
  }
  stop() {
    if (this.stopped) return
    this.stopped = true
    this.onended?.()
  }
}
let contexts: FakeContext[] = []
class FakeContext {
  state = 'suspended'
  onstatechange: (() => void) | null = null
  destination = new FakeNode()
  sources: FakeSource[] = []
  streamDestination = Object.assign(new FakeNode(), { stream: new FakeStream([new FakeTrack()]) })
  constructor() {
    contexts.push(this)
  }
  createGain = () => new FakeNode()
  createMediaStreamDestination = () => this.streamDestination
  createBufferSource = () => {
    const s = new FakeSource()
    this.sources.push(s)
    return s
  }
  decodeAudioData = async (data: ArrayBuffer) => {
    if (data.byteLength === 0) throw new DOMException('Unable to decode audio data', 'EncodingError')
    return { duration: 0.02 }
  }
  resume = async () => {
    this.state = 'running'
  }
  close = async () => {
    this.state = 'closed'
  }
}
let connections: FakePeer[] = []
class FakePeer {
  connectionState = 'new'
  added: unknown[] = []
  ontrack: ((e: { streams: FakeStream[]; track: FakeTrack }) => void) | null = null
  onicecandidate: ((e: { candidate: unknown }) => void) | null = null
  onconnectionstatechange: (() => void) | null = null
  constructor() {
    connections.push(this)
  }
  addTrack(track: unknown) {
    this.added.push(track)
  }
  addIceCandidate = async () => undefined
  createOffer = async () => ({ type: 'offer', sdp: 'v=0' })
  createAnswer = async () => ({ type: 'answer', sdp: 'v=0' })
  setLocalDescription = async () => undefined
  setRemoteDescription = async (d: { type: string }) => {
    // The receiving end hears the sender's track once it has the offer.
    if (d.type === 'offer') queueMicrotask(() => this.ontrack?.({ streams: [new FakeStream([new FakeTrack()])], track: new FakeTrack() }))
  }
  close() {
    this.connectionState = 'closed'
  }
}
let elements: FakeElement[] = []
class FakeElement {
  paused = true
  srcObject: unknown = null
  refuse = false
  constructor() {
    elements.push(this)
  }
  addEventListener() {}
  play = async () => {
    if (this.refuse) throw new DOMException('play() failed', 'NotAllowedError')
    this.paused = false
  }
  pause() {
    this.paused = true
  }
}

const env = (refuse = false): CallAudioEnv => ({
  AudioContext: FakeContext as unknown as typeof AudioContext,
  RTCPeerConnection: FakePeer as unknown as typeof RTCPeerConnection,
  audio: () => Object.assign(new FakeElement(), { refuse }) as unknown as HTMLAudioElement,
})
const mp3 = () => new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/mpeg' })

beforeEach(() => {
  contexts = []
  connections = []
  elements = []
  useLiveAudio.setState({ callAudio: 'on' })
  vi.mocked(logMedia).mockClear()
})
afterEach(async () => {
  await liveChanged(false, env())
})

const ANDROID = 'Mozilla/5.0 (Linux; Android 15; SM-F956B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Mobile Safari/537.36'
const IPHONE =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 19_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/19.1 Mobile/15E148 Safari/604.1'
const LINUX = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36'
const MAC = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/19.1 Safari/605.1.15'

const TABLET = 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36'

it('knows a phone OS by the platform the browser says it is on, else by its user agent', () => {
  expect(phoneOS({ userAgent: TABLET, userAgentData: { platform: 'Android' } })).toBe(true) // a tablet, an unfolded phone
  expect(phoneOS({ userAgent: IPHONE, userAgentData: { platform: 'iOS' } })).toBe(true)
  expect(phoneOS({ userAgent: LINUX, userAgentData: { platform: 'Linux' } })).toBe(false) // a desktop Chrome, a car's browser
  expect(phoneOS({ userAgent: MAC, userAgentData: { platform: 'macOS' } })).toBe(false)
  expect(phoneOS({ userAgent: ANDROID })).toBe(true)
  expect(phoneOS({ userAgent: TABLET })).toBe(true)
  expect(phoneOS({ userAgent: IPHONE })).toBe(true)
  expect(phoneOS({ userAgent: LINUX })).toBe(false) // also Android's desktop-site mode: On covers it
  expect(phoneOS({ userAgent: MAC })).toBe(false)
})

it('takes the call path while Live is on and the browser able: on, or auto on a phone OS; else media', () => {
  expect(readAloudPath(true, 'auto', true, true)).toBe('webrtc') // a phone OS
  expect(readAloudPath(true, 'auto', true, false)).toBe('media') // a computer, a car's own browser
  expect(readAloudPath(true, 'on', true, false)).toBe('webrtc') // the setting wins over auto
  expect(readAloudPath(true, 'off', true, true)).toBe('media')
  expect(readAloudPath(false, 'on', true, true)).toBe('media')
  expect(readAloudPath(true, 'on', false, true)).toBe('media')
})

it('auto on a desktop OS keeps the media path, on an Android tablet takes the call path; the route says why', async () => {
  vi.stubGlobal('navigator', { userAgent: LINUX, userAgentData: { mobile: false, platform: 'Linux' } })
  useLiveAudio.setState({ callAudio: 'auto' })
  await liveChanged(true, env())
  expect(callAudio()).toBeNull()
  expect(logMedia).toHaveBeenLastCalledWith('route', { path: 'media', live: true, setting: 'auto', auto: 'not phone os' })
  vi.stubGlobal('navigator', { userAgent: TABLET, userAgentData: { mobile: false, platform: 'Android' } }) // mobile false: a tablet
  await liveChanged(true, env())
  expect(callAudio()).not.toBeNull()
  expect(logMedia).toHaveBeenLastCalledWith('route', { path: 'webrtc', live: true, setting: 'auto', auto: 'phone os' })
  vi.unstubAllGlobals()
})

it('sends a context’s stream from one connection to the other, and plays the far end in an element', async () => {
  const call = await openCallAudio(env())
  const [sender, receiver] = connections
  expect(sender!.added).toHaveLength(1) // the destination's track
  expect(elements[0]!.srcObject).toBeInstanceOf(FakeStream) // the receiver's remote stream
  expect(elements[0]!.paused).toBe(false)
  expect(contexts[0]!.state).toBe('running')
  expect(receiver!.connectionState).toBe('new')
  await call.close()
})

it('plays each piece to its end and lets its source go; Live stopped lets everything go', async () => {
  const call = await openCallAudio(env())
  await call.play(mp3())
  await call.play(mp3())
  const [context] = contexts
  expect(context!.sources).toHaveLength(2)
  expect(context!.sources.every((s) => s.started && s.connected.size === 0)).toBe(true) // none left connected
  await call.close()
  expect(connections.map((c) => c.connectionState)).toEqual(['closed', 'closed'])
  expect(context!.streamDestination.stream.getTracks().every((t) => t.readyState === 'ended')).toBe(true)
  expect(context!.state).toBe('closed')
  expect(elements[0]!.srcObject).toBeNull()
  await expect(call.play(mp3())).rejects.toThrow('closed')
})

it('stops what it plays at once (its play resolves), and a piece it cannot decode fails', async () => {
  const call = await openCallAudio(env())
  const playing = call.play(mp3())
  await new Promise((r) => setTimeout(r, 0))
  call.stop()
  await playing
  expect(contexts[0]!.sources[0]!.stopped).toBe(true)
  await expect(call.play(new Blob([]))).rejects.toThrow('Unable to decode')
  await call.close()
})

it('lets go of what it made when it cannot open (the element refused), so Read aloud plays as media', async () => {
  await expect(openCallAudio(env(true))).rejects.toThrow('play() failed')
  expect(connections.map((c) => c.connectionState)).toEqual(['closed', 'closed'])
  expect(contexts[0]!.state).toBe('closed')
})

it('opens with Live and closes with it; follows the setting turned off while Live is on', async () => {
  await liveChanged(true, env())
  expect(callAudio()).not.toBeNull()
  expect(useCallRoute.getState().open).toBe(true)
  useLiveAudio.setState({ callAudio: 'off' })
  await new Promise((r) => setTimeout(r, 0))
  await liveChanged(true, env()) // settles what the setting started
  expect(callAudio()).toBeNull()
  expect(useCallRoute.getState().open).toBe(false)
  expect(connections.every((c) => c.connectionState === 'closed')).toBe(true)
  useLiveAudio.setState({ callAudio: 'on' })
  await liveChanged(true, env())
  expect(useCallRoute.getState().open).toBe(true)
  await liveChanged(false, env())
  expect(callAudio()).toBeNull()
  expect(connections.every((c) => c.connectionState === 'closed')).toBe(true)
  expect(contexts.every((c) => c.state === 'closed')).toBe(true)
})
