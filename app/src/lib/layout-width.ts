/**
 * A box's width as laid out, unrounded, before any transform or `scale` (a chip at 0.96 while it comes in): its
 * used width; `offsetWidth` where none is computed (not laid out). `offsetWidth`, `clientWidth` and `scrollWidth`
 * round to whole pixels: a box given 149 px for words 149.08 px wide shows them with an ellipsis.
 */
export function layoutWidth(el: Element) {
  const width = parseFloat(getComputedStyle(el).width)
  return Number.isFinite(width) ? width : el instanceof HTMLElement ? el.offsetWidth : 0
}
