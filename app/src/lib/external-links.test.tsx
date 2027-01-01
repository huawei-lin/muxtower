import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { MarkdownLink } from '@/components/ui/markdown-link'
import { TextLink } from '@/components/ui/text-link'
import { isIosStandalone, rewriteExternalHref, useExternalLinkPrefs } from './external-links'

const origUA = Object.getOwnPropertyDescriptor(navigator, 'userAgent')
const origPlatform = Object.getOwnPropertyDescriptor(navigator, 'platform')
const origTouchPoints = Object.getOwnPropertyDescriptor(navigator, 'maxTouchPoints')
const origStandalone = Object.getOwnPropertyDescriptor(navigator, 'standalone')
const origMatchMedia = window.matchMedia

function mockEnv({
  ua = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148',
  platform = 'iPhone',
  maxTouchPoints = 5,
  standalone = true,
  matchStandalone = true,
}: {
  ua?: string
  platform?: string
  maxTouchPoints?: number
  standalone?: boolean
  matchStandalone?: boolean
} = {}) {
  Object.defineProperty(navigator, 'userAgent', { value: ua, configurable: true })
  Object.defineProperty(navigator, 'platform', { value: platform, configurable: true })
  Object.defineProperty(navigator, 'maxTouchPoints', { value: maxTouchPoints, configurable: true })
  Object.defineProperty(navigator, 'standalone', { value: standalone, configurable: true })
  window.matchMedia = ((query: string) => ({
    matches: query === '(display-mode: standalone)' ? matchStandalone : false,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  })) as unknown as typeof window.matchMedia
}

beforeEach(() => {
  localStorage.clear()
  useExternalLinkPrefs.setState({ browser: 'default' })
})

afterEach(() => {
  if (origUA) Object.defineProperty(navigator, 'userAgent', origUA)
  if (origPlatform) Object.defineProperty(navigator, 'platform', origPlatform)
  if (origTouchPoints) Object.defineProperty(navigator, 'maxTouchPoints', origTouchPoints)
  if (origStandalone) Object.defineProperty(navigator, 'standalone', origStandalone)
  else Reflect.deleteProperty(navigator, 'standalone')
  window.matchMedia = origMatchMedia
})

describe('external-links', () => {
  it('rewrites http and https URLs for each supported browser on iOS standalone', () => {
    const opts = { iosStandalone: true, currentOrigin: 'https://muxtower.example.com' }
    expect(rewriteExternalHref('https://github.com/a/b?x=1&y=中文#top', 'chrome', opts)).toEqual({
      href: 'googlechromes://github.com/a/b?x=1&y=%E4%B8%AD%E6%96%87#top',
      rewritten: true,
    })
    expect(rewriteExternalHref('http://192.168.1.5:8080/status', 'chrome', opts)).toEqual({
      href: 'googlechrome://192.168.1.5:8080/status',
      rewritten: true,
    })
    expect(rewriteExternalHref('https://example.com/p', 'safari', opts)).toEqual({
      href: 'x-safari-https://example.com/p',
      rewritten: true,
    })
    expect(rewriteExternalHref('https://example.com/p', 'edge', opts)).toEqual({
      href: 'microsoft-edge-https://example.com/p',
      rewritten: true,
    })
    expect(rewriteExternalHref('https://example.com/p?a=1', 'firefox', opts)).toEqual({
      href: 'firefox://open-url?url=https%3A%2F%2Fexample.com%2Fp%3Fa%3D1',
      rewritten: true,
    })
    expect(rewriteExternalHref('https://example.com/p?a=1', 'brave', opts)).toEqual({
      href: 'brave://open-url?url=https%3A%2F%2Fexample.com%2Fp%3Fa%3D1',
      rewritten: true,
    })
  })

  it('never rewrites when default, non-iOS-standalone, same-origin, anchor, or non-http(s)', () => {
    const ios = { iosStandalone: true, currentOrigin: 'https://muxtower.example.com' }
    expect(rewriteExternalHref('https://example.com', 'default', ios)).toEqual({ href: 'https://example.com', rewritten: false })
    expect(rewriteExternalHref('https://example.com', 'chrome', { iosStandalone: false, currentOrigin: ios.currentOrigin })).toEqual({
      href: 'https://example.com',
      rewritten: false,
    })
    expect(rewriteExternalHref('https://muxtower.example.com/settings', 'chrome', ios)).toEqual({
      href: 'https://muxtower.example.com/settings',
      rewritten: false,
    })
    expect(rewriteExternalHref('#section', 'chrome', ios)).toEqual({ href: '#section', rewritten: false })
    expect(rewriteExternalHref('/settings', 'chrome', ios)).toEqual({ href: '/settings', rewritten: false })
    expect(rewriteExternalHref('mailto:test@example.com', 'chrome', ios)).toEqual({
      href: 'mailto:test@example.com',
      rewritten: false,
    })
    expect(rewriteExternalHref('javascript:alert(1)', 'chrome', ios)).toEqual({
      href: 'javascript:alert(1)',
      rewritten: false,
    })
  })

  it('detects iPhone and iPadOS standalone PWAs, but not macOS desktop PWAs or normal iOS tabs', () => {
    mockEnv({ ua: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)', standalone: true })
    expect(isIosStandalone()).toBe(true)

    // iPadOS desktop-class UA (MacIntel + multi-touch)
    mockEnv({
      ua: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15',
      platform: 'MacIntel',
      maxTouchPoints: 5,
      standalone: false,
      matchStandalone: true,
    })
    expect(isIosStandalone()).toBe(true)

    // macOS desktop Chrome PWA must NOT be treated as iOS standalone
    mockEnv({
      ua: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/130.0.0.0',
      platform: 'MacIntel',
      maxTouchPoints: 0,
      standalone: false,
      matchStandalone: true,
    })
    expect(isIosStandalone()).toBe(false)

    // Regular iOS Safari tab (not standalone)
    mockEnv({ standalone: false, matchStandalone: false })
    expect(isIosStandalone()).toBe(false)
  })

  it('sanitizes invalid persisted values back to default', async () => {
    localStorage.setItem('muxtower.external-links', JSON.stringify({ state: { browser: 'evil-scheme' }, version: 1 }))
    await useExternalLinkPrefs.persist.rehydrate()
    expect(useExternalLinkPrefs.getState().browser).toBe('default')
  })

  it('rewrites MarkdownLink and TextLink on iOS standalone and drops target="_blank"', () => {
    mockEnv()
    useExternalLinkPrefs.getState().setBrowser('chrome')
    render(
      <div>
        <MarkdownLink href="https://openai.com/docs?q=1">OpenAI</MarkdownLink>
        <TextLink href="https://example.org/changelog" target="_blank" rel="noreferrer">
          Changes
        </TextLink>
      </div>,
    )
    const md = screen.getByRole('link', { name: 'OpenAI' })
    expect(md).toHaveAttribute('href', 'googlechromes://openai.com/docs?q=1')
    expect(md).not.toHaveAttribute('target')

    const text = screen.getByRole('link', { name: 'Changes' })
    expect(text).toHaveAttribute('href', 'googlechromes://example.org/changelog')
    expect(text).not.toHaveAttribute('target')
  })

  it('keeps target="_blank" and original href on desktop even when chrome is selected', () => {
    mockEnv({
      ua: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/130.0.0.0',
      platform: 'MacIntel',
      maxTouchPoints: 0,
      standalone: false,
      matchStandalone: true,
    })
    useExternalLinkPrefs.getState().setBrowser('chrome')
    render(<MarkdownLink href="https://openai.com/docs">OpenAI</MarkdownLink>)
    const md = screen.getByRole('link', { name: 'OpenAI' })
    expect(md).toHaveAttribute('href', 'https://openai.com/docs')
    expect(md).toHaveAttribute('target', '_blank')
  })
})
