import type { CSSProperties } from 'react'
import { cn } from '@/lib/cn'

/** An image's shape drawn in the text colour: the image is a CSS mask over `currentColor`, so it follows the
 *  theme, its own colours are ignored, and nothing in it runs (an SVG drawn so is never markup in the page).
 *  `url` is a same-origin or blob: URL; the box is the caller's (size it with `className`). */
export function MaskIcon({ url, className }: { url: string; className?: string }) {
  const mask = `url("${url.replace(/["\\\n]/g, '')}")`
  const style: CSSProperties = {
    maskImage: mask,
    WebkitMaskImage: mask,
    maskSize: 'contain',
    WebkitMaskSize: 'contain',
    maskRepeat: 'no-repeat',
    WebkitMaskRepeat: 'no-repeat',
    maskPosition: 'center',
    WebkitMaskPosition: 'center',
  }
  return <span aria-hidden data-mask-icon="" className={cn('inline-block bg-current', className)} style={style} />
}
