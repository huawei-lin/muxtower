/**
 * A box's width as laid out, unrounded, before any transform or `scale` (a chip at 0.96 while it comes in): its
 * used width; `offsetWidth` where none is computed (not laid out). `offsetWidth`, `clientWidth` and `scrollWidth`
 * round to whole pixels: a box given 149 px for words 149.08 px wide shows them with an ellipsis.
 */
export function layoutWidth(el: Element) {
  const width = parseFloat(getComputedStyle(el).width)
  return Number.isFinite(width) ? width : el instanceof HTMLElement ? el.offsetWidth : 0
}

/** The width a box lays its children out in, unrounded: its layout width inside its padding and border (what
 *  `clientWidth` gives, rounded, with no scrollbar). */
export function innerWidth(el: Element) {
  const style = getComputedStyle(el)
  const px = (value: string) => parseFloat(value) || 0
  const edges = px(style.paddingLeft) + px(style.paddingRight) + px(style.borderLeftWidth) + px(style.borderRightWidth)
  const width = parseFloat(style.width)
  // A computed width is the content box's unless `border-box`; offsetWidth (not laid out) is always the border box.
  if (Number.isFinite(width)) return style.boxSizing === 'border-box' ? width - edges : width
  return (el instanceof HTMLElement ? el.offsetWidth : 0) - edges
}
