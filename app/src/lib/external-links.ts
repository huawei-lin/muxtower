import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { safeJSONStorage } from '@/lib/safe-storage'

export type ExternalBrowser = 'default' | 'chrome' | 'safari' | 'edge' | 'firefox' | 'brave'

export const EXTERNAL_BROWSERS: readonly { value: ExternalBrowser; label: string }[] = [
  { value: 'default', label: 'In-app (default)' },
  { value: 'chrome', label: 'Chrome' },
  { value: 'safari', label: 'Safari' },
  { value: 'edge', label: 'Edge' },
  { value: 'firefox', label: 'Firefox' },
  { value: 'brave', label: 'Brave' },
]

const VALID_BROWSERS = new Set<string>(EXTERNAL_BROWSERS.map((b) => b.value))

function sanitizeBrowser(value: unknown): ExternalBrowser {
  return typeof value === 'string' && VALID_BROWSERS.has(value) ? (value as ExternalBrowser) : 'default'
}

interface ExternalLinkPrefs {
  browser: ExternalBrowser
  setBrowser: (browser: ExternalBrowser) => void
}

/** Per-device preference for how external web links open from an iOS/iPadOS Home Screen PWA. */
export const useExternalLinkPrefs = create<ExternalLinkPrefs>()(
  persist(
    (set) => ({
      browser: 'default',
      setBrowser: (browser) => set({ browser: sanitizeBrowser(browser) }),
    }),
    {
      name: 'muxtower.external-links',
      version: 1,
      storage: safeJSONStorage(),
      merge: (persisted, current) => {
        const raw = persisted && typeof persisted === 'object' ? (persisted as Record<string, unknown>) : {}
        return { ...current, browser: sanitizeBrowser(raw.browser) }
      },
    },
  ),
)

/** True on iPhone, iPad, and iPadOS desktop-class Safari (MacIntel with multi-touch). */
export function isIosDevice(): boolean {
  if (typeof navigator === 'undefined') return false
  const ua = navigator.userAgent ?? ''
  if (/iPhone|iPad|iPod/i.test(ua)) return true
  return navigator.platform === 'MacIntel' && (navigator.maxTouchPoints ?? 0) > 1
}

/** True only when running inside an iOS/iPadOS Home Screen standalone PWA (never macOS desktop PWAs or normal tabs). */
export function isIosStandalone(): boolean {
  if (typeof window === 'undefined' || !isIosDevice()) return false
  if ((window.navigator as Navigator & { standalone?: boolean }).standalone === true) return true
  return window.matchMedia?.('(display-mode: standalone)').matches ?? false
}

/** Rewrites an external `http(s)://` URL to a browser-specific URL scheme when running in an iOS Home Screen PWA
 *  and the owner chose a browser other than the in-app overlay. Leaves same-origin, non-http(s), and non-iOS links intact. */
export function rewriteExternalHref(
  href: string | undefined,
  browser: ExternalBrowser,
  opts?: { iosStandalone?: boolean; currentOrigin?: string },
): { href: string | undefined; rewritten: boolean } {
  if (!href || browser === 'default') return { href, rewritten: false }
  const standalone = opts?.iosStandalone ?? isIosStandalone()
  if (!standalone) return { href, rewritten: false }
  const trimmed = href.trim()
  if (!trimmed || trimmed.startsWith('#') || trimmed.startsWith('/')) return { href, rewritten: false }
  let parsed: URL
  try {
    parsed = new URL(trimmed)
  } catch {
    return { href, rewritten: false }
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return { href, rewritten: false }
  const origin = opts?.currentOrigin ?? (typeof window !== 'undefined' ? window.location.origin : '')
  if (origin && parsed.origin === origin) return { href, rewritten: false }

  const rest = parsed.href.slice(parsed.protocol.length + 2)
  switch (browser) {
    case 'chrome':
      return { href: `${parsed.protocol === 'https:' ? 'googlechromes' : 'googlechrome'}://${rest}`, rewritten: true }
    case 'safari':
      return { href: `x-safari-${parsed.href}`, rewritten: true }
    case 'edge':
      return { href: `microsoft-edge-${parsed.href}`, rewritten: true }
    case 'firefox':
      return { href: `firefox://open-url?url=${encodeURIComponent(parsed.href)}`, rewritten: true }
    case 'brave':
      return { href: `brave://open-url?url=${encodeURIComponent(parsed.href)}`, rewritten: true }
  }
}

/** Resolves `href` and `target` for an anchor element: when rewritten to a custom browser scheme on iOS standalone,
 *  drops `target="_blank"` so iOS hands the URL directly to the target browser without spawning a blank modal sheet. */
export function useExternalLinkProps(
  href: string | undefined,
  target: string | undefined,
): { href: string | undefined; target: string | undefined; rewritten: boolean } {
  const browser = useExternalLinkPrefs((s) => s.browser)
  const result = rewriteExternalHref(href, browser)
  return {
    href: result.href,
    target: result.rewritten ? undefined : target,
    rewritten: result.rewritten,
  }
}
