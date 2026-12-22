import { toString as qrSvg } from 'qrcode'
import { useEffect, useState, useSyncExternalStore } from 'react'
import { cn } from '@/lib/cn'
import { look } from './intents'

/** Codes read off a screen from arm's length or across a car (pairing by request): `hero` the short code a
 *  waiting screen shows, `heroMatch` its 4-digit match code in the accent, `match` the match code on the phone
 *  that allows it (the biggest thing there), `short` a short code in a line. Not `ink.readout`: that one is
 *  body-sized, a code among other text. */
export const codeInk = {
  hero: 'font-mono text-4xl font-semibold tracking-wider text-fg sm:text-5xl',
  heroMatch: 'font-mono text-4xl font-semibold tracking-widest tabular-nums text-accent',
  match: 'font-mono text-4xl font-semibold tracking-widest tabular-nums text-fg',
  short: 'font-mono text-xl font-semibold tracking-wider tabular-nums text-fg',
} as const

/** A page's own title read from arm's length (a car's screen), larger than `ink.title`. */
export const pageTitleLarge = 'text-2xl font-semibold text-fg sm:text-3xl'

/** The smallest a QR is drawn: about 6 cm at the CSS reference pixel, so a phone held 30–50 cm away reads it. */
export const QR_MIN_PX = 240
/** The largest: a QR is a way in, never the whole screen. */
export const QR_MAX_PX = 420
/** Its share of the viewport's short side between the two. */
export const QR_SHARE = 0.45
/** What the page around it keeps on each side. */
const QR_GUTTER_PX = 16

/** How wide (and tall) a QR to scan is drawn in a viewport: `QR_SHARE` of its short side, never under
 *  `QR_MIN_PX` nor over `QR_MAX_PX`, and never wider than the viewport less its gutters (a screen too narrow
 *  for the minimum gets what it has). */
export function qrSide({ width, height }: { width: number; height: number }): number {
  const room = Math.max(0, width - 2 * QR_GUTTER_PX)
  const wanted = Math.min(Math.max(QR_MIN_PX, Math.min(width, height) * QR_SHARE), QR_MAX_PX)
  return Math.floor(Math.min(wanted, room))
}

const subscribeResize = (onChange: () => void) => {
  window.addEventListener('resize', onChange)
  return () => window.removeEventListener('resize', onChange)
}
const viewportKey = () => `${window.innerWidth}x${window.innerHeight}`

function useViewportSide() {
  const key = useSyncExternalStore(subscribeResize, viewportKey, () => '0x0')
  const [width, height] = key.split('x').map(Number)
  return qrSide({ width, height })
}

/** A QR for a phone's camera, sized by `qrSide` for the viewport: four modules of quiet zone and error
 *  correction M, drawn as SVG (crisp at any size), dark on light in either theme. */
export function QrCode({ text, label }: { text: string; label: string }) {
  const side = useViewportSide()
  const [src, setSrc] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    void qrSvg(text, { type: 'svg', margin: 4, errorCorrectionLevel: 'M' }).then(
      (svg) => live && setSrc(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`),
    )
    return () => {
      live = false
    }
  }, [text])
  const box = { width: side, height: side }
  return src ? (
    <img src={src} alt={label} data-qr-code="" {...box} className="block max-w-none shrink-0 rounded-md" />
  ) : (
    <div role="img" aria-label={label} data-qr-code="" style={box} className={cn(look.panel, 'max-w-none shrink-0')} />
  )
}
