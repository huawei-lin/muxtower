import { useQuery } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** How long a mark that could not be had (a 404: a node's, before its node said hello again after the hub
 *  restarted) waits before it is asked again. */
export const ICON_AGAIN_MS = 60_000

export interface RuntimeIconData {
  url: string
  colored: boolean
  currentColorOnly: boolean
}

const IGNORED_PAINTS = new Set(['none', 'transparent', 'currentcolor', 'inherit', 'initial', 'unset', 'context-fill', 'context-stroke'])
const ACHROMATIC_NAMES: Record<string, number> = {
  black: 0,
  white: 255,
  gray: 128,
  grey: 128,
  silver: 192,
  darkgray: 169,
  darkgrey: 169,
  dimgray: 105,
  dimgrey: 105,
  lightgray: 211,
  lightgrey: 211,
  gainsboro: 220,
  whitesmoke: 245,
}
const SKIP_SUBTREES = new Set(['mask', 'clippath', 'title', 'desc', 'metadata'])

function classifyPaint(raw: string): { chromatic: boolean; tone: number } | null {
  const value = raw.trim().toLowerCase()
  if (!value || IGNORED_PAINTS.has(value) || value.startsWith('url(') || value.startsWith('var(')) return null
  if (value in ACHROMATIC_NAMES) return { chromatic: false, tone: ACHROMATIC_NAMES[value]! }
  const hex = /^#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/.exec(value)?.[1]
  if (hex) {
    const rgb =
      hex.length <= 4
        ? hex
            .slice(0, 3)
            .split('')
            .map((c) => parseInt(c + c, 16))
        : [parseInt(hex.slice(0, 2), 16), parseInt(hex.slice(2, 4), 16), parseInt(hex.slice(4, 6), 16)]
    const [r, g, b] = rgb as [number, number, number]
    return { chromatic: r !== g || g !== b, tone: r }
  }
  const rgbMatch = /^rgba?\(\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)/.exec(value)
  if (rgbMatch) {
    const r = Math.round(Number(rgbMatch[1]))
    const g = Math.round(Number(rgbMatch[2]))
    const b = Math.round(Number(rgbMatch[3]))
    return { chromatic: r !== g || g !== b, tone: r }
  }
  return { chromatic: true, tone: -1 }
}

/** Inspect an SVG mark's paint palette: whether it carries brand colours/gradients/multiple tones (`colored`)
 *  and whether it explicitly paints only with `currentColor` (`currentColorOnly`, so even a downloaded vendor
 *  mark adapts to the light and dark themes via CSS mask). */
export function inspectSvg(svg: string): { colored: boolean; currentColorOnly: boolean } {
  if (typeof DOMParser === 'undefined') return { colored: false, currentColorOnly: false }
  const doc = new DOMParser().parseFromString(svg, 'image/svg+xml')
  const root = doc.documentElement
  if (!root || root.localName.toLowerCase() !== 'svg' || doc.getElementsByTagName('parsererror').length > 0) {
    return { colored: false, currentColorOnly: false }
  }
  const achromatic = new Set<number>()
  let usesCurrentColor = false
  let hasNonCurrentPaint = false
  const inspect = (el: Element): boolean => {
    const tag = el.localName.toLowerCase()
    if (SKIP_SUBTREES.has(tag)) return false
    if (tag === 'lineargradient' || tag === 'radialgradient') return true
    const paints: string[] = []
    for (const attr of ['fill', 'stroke', 'stop-color']) {
      const v = el.getAttribute(attr)
      if (v !== null) paints.push(v)
    }
    const style = el.getAttribute('style')
    if (style) {
      for (const decl of style.split(';')) {
        const [prop, val] = decl.split(':')
        if (!prop || !val) continue
        const key = prop.trim().toLowerCase()
        if (key === 'fill' || key === 'stroke' || key === 'stop-color') paints.push(val)
      }
    }
    for (const raw of paints) {
      if (raw.trim().toLowerCase() === 'currentcolor') {
        usesCurrentColor = true
        continue
      }
      const info = classifyPaint(raw)
      if (!info) continue
      hasNonCurrentPaint = true
      if (info.chromatic) return true
      achromatic.add(info.tone)
      if (achromatic.size >= 2) return true
    }
    for (let child = el.firstElementChild; child; child = child.nextElementSibling) {
      if (inspect(child)) return true
    }
    return false
  }
  const colored = inspect(root)
  return { colored, currentColorOnly: !colored && usesCurrentColor && !hasNonCurrentPaint }
}

/** Whether an SVG mark carries its own colour palette (a brand colour, gradient, or multiple distinct tones)
 *  rather than being a single-colour monochrome shape meant to be tinted via `currentColor` mask. */
export function isColoredSvg(svg: string): boolean {
  return inspectSvg(svg).colored
}

/** A runtime's mark (`RuntimeInfo.icon`, `Session.runtime_icon`) as a blob: URL to draw, fetched with the
 *  daemon's token (a CSS mask could not send it). Named by its content, so asked once per page, and its URL
 *  made once and kept for the page's life: a page holds a handful of marks, and every row shares the one URL. */
export function useRuntimeIcon(daemonId: string | undefined, iconId: string | null | undefined) {
  const client = useDaemonClient(daemonId ?? '')
  return useQuery<RuntimeIconData>({
    queryKey: daemonKey(daemonId ?? '', 'runtime-icon', iconId),
    enabled: Boolean(daemonId && iconId) && client !== null,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: 1,
    // Not had: asked again now and then, so it shows once its node said hello (the generic mark till then).
    refetchInterval: (query) => (query.state.status === 'error' ? ICON_AGAIN_MS : false),
    queryFn: async () => {
      const blob = unwrap(
        await client!.GET('/v1/runtimes/icons/{icon_id}', { params: { path: { icon_id: iconId! } }, parseAs: 'blob' }),
      ) as Blob
      const text = await blob.text()
      return { url: URL.createObjectURL(blob), ...inspectSvg(text) }
    },
  })
}
