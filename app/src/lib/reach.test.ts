import { describe, expect, it } from 'vitest'
import { pairAddress, blockedBeforeTrying, isPrivate, whyUnreachable, withScheme } from './reach'

const hosted = { protocol: 'https:', hostname: 'app.muxtower.dev' }
const own = { protocol: 'http:', hostname: '192.168.1.20' }
const failed = new TypeError('Failed to fetch')

describe('why a daemon could not be reached', () => {
  it('says before trying that an https page cannot call plain http, and how to do it instead', () => {
    const said = blockedBeforeTrying('http://192.168.1.20:8731', hosted)
    expect(said).toContain('blocks a plain-HTTP daemon (http://192.168.1.20:8731)')
    expect(said).toContain('muxtower expose tailscale')
    expect(blockedBeforeTrying('http://127.0.0.1:8731', hosted)).toBeNull() // this machine's own: allowed
    expect(blockedBeforeTrying('https://nas.tailnet.ts.net', hosted)).toBeNull()
  })

  it('shows the address it tried when no scheme was typed', () => {
    expect(withScheme('192.168.1.20:8731')).toBe('http://192.168.1.20:8731')
    expect(whyUnreachable('192.168.1.20:8731', failed, hosted)).toContain('http://192.168.1.20:8731')
  })

  it('names the private-network restriction for a public page and a private address', () => {
    expect(isPrivate('192.168.1.20') && isPrivate('100.101.1.2') && isPrivate('mac.local')).toBe(true)
    expect(isPrivate('8.8.8.8') || isPrivate('app.muxtower.dev')).toBe(false)
    expect(whyUnreachable('https://100.101.1.2', failed, hosted)).toContain('private network access')
    expect(whyUnreachable('http://192.168.1.5:8731', failed, own)).not.toContain('private network')
  })

  it('otherwise says what to check, never just that it cannot reach', () => {
    const said = whyUnreachable('https://daemon.example', failed, hosted)
    expect(said).toContain('No answer from https://daemon.example')
    expect(said).toContain('`host`')
  })
})

describe('pairing destinations', () => {
  it('resolves a bare host once, without changing an explicit protocol or port', () => {
    expect(pairAddress('box.example:80/', hosted)).toEqual({ url: 'https://box.example:80', problem: null })
    expect(pairAddress('box.example:8741', own).url).toBe('http://box.example:8741')
    expect(pairAddress('https://box.example/path/', own).url).toBe('https://box.example/path')
    expect(pairAddress('http://box.example', hosted)).toMatchObject({
      url: 'http://box.example',
      problem: expect.stringContaining('uses HTTP.'),
    })
    for (const host of ['127.0.0.1', 'localhost', '[::1]']) {
      expect(pairAddress(host + ':8741', hosted)).toEqual({ url: 'http://' + host + ':8741', problem: null })
    }
  })
  it.each([
    '',
    'http://',
    'https:/box',
    'https//box',
    '//box',
    'bad host',
    'ftp://box',
    'box:99999',
    'https://a:b@box',
    'box?token=x',
    'box#c=x',
  ])('rejects malformed or sensitive input %s', (address) => {
    expect(pairAddress(address, hosted)).toMatchObject({ url: '', problem: expect.any(String) })
  })
})
