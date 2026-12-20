export interface ZoomTransform {
  scale: number
  x: number
  y: number
}

export const IDENTITY_ZOOM: ZoomTransform = { scale: 1, x: 0, y: 0 }
export const MIN_ZOOM = 1
export const MAX_ZOOM = 5
export const DOUBLE_TAP_ZOOM = 2
export const ZOOM_RESET_EPSILON = 1.01

const WHEEL_LINE_PX = 32
const WHEEL_PAGE_PX = 400
const PINCH_WHEEL_SENSITIVITY = 0.01
const MOUSE_WHEEL_SENSITIVITY = 0.0025

/** Converts a wheel event (mouse wheel, trackpad scroll, or ctrl+wheel pinch) into a multiplicative zoom factor. */
export function wheelZoomFactor(e: Pick<WheelEvent, 'deltaY' | 'deltaMode' | 'ctrlKey'>): number {
  const px = e.deltaMode === 1 ? e.deltaY * WHEEL_LINE_PX : e.deltaMode === 2 ? e.deltaY * WHEEL_PAGE_PX : e.deltaY
  return Math.exp(-px * (e.ctrlKey ? PINCH_WHEEL_SENSITIVITY : MOUSE_WHEEL_SENSITIVITY))
}

export interface StageMetrics {
  stageWidth: number
  stageHeight: number
  stageCenterX: number
  stageCenterY: number
  contentWidth: number
  contentHeight: number
}

/** Measures the viewport stage and untransformed content box for focal-point zooming and pan clamping. */
export function measureStage(stage: HTMLElement | null, content: HTMLElement | null): StageMetrics | null {
  if (!stage) return null
  const rect = stage.getBoundingClientRect()
  const stageWidth = stage.clientWidth || rect.width
  const stageHeight = stage.clientHeight || rect.height
  if (stageWidth <= 0 || stageHeight <= 0) return null
  return {
    stageWidth,
    stageHeight,
    stageCenterX: rect.left + rect.width / 2,
    stageCenterY: rect.top + rect.height / 2,
    contentWidth: content ? content.offsetWidth : 0,
    contentHeight: content ? content.offsetHeight : 0,
  }
}

/** Clamps pan translation so a zoomed image cannot be dragged out of the stage when layout sizes are known. */
export function clampPan(scale: number, x: number, y: number, metrics: StageMetrics | null): { x: number; y: number } {
  if (scale <= MIN_ZOOM) return { x: 0, y: 0 }
  if (!metrics) return { x, y }
  const { stageWidth, stageHeight, contentWidth, contentHeight } = metrics
  if (stageWidth <= 0 || stageHeight <= 0 || contentWidth <= 0 || contentHeight <= 0) return { x, y }
  const maxX = Math.max(0, (contentWidth * scale - stageWidth) / 2)
  const maxY = Math.max(0, (contentHeight * scale - stageHeight) / 2)
  return {
    x: Math.min(maxX, Math.max(-maxX, x)),
    y: Math.min(maxY, Math.max(-maxY, y)),
  }
}

/** Computes a new zoom transform that keeps the image point under `startFocal` anchored under `currentFocal`. */
export function zoomAtPoint(
  base: ZoomTransform,
  nextScale: number,
  startFocal: { x: number; y: number },
  currentFocal: { x: number; y: number },
  metrics: StageMetrics | null,
  maxScale = MAX_ZOOM,
): ZoomTransform {
  const scale = Math.min(maxScale, Math.max(MIN_ZOOM, nextScale))
  if (scale <= MIN_ZOOM) return IDENTITY_ZOOM
  if (!metrics) return { scale, x: base.x, y: base.y }
  const u = (startFocal.x - metrics.stageCenterX - base.x) / base.scale
  const v = (startFocal.y - metrics.stageCenterY - base.y) / base.scale
  const rawX = currentFocal.x - metrics.stageCenterX - scale * u
  const rawY = currentFocal.y - metrics.stageCenterY - scale * v
  const clamped = clampPan(scale, rawX, rawY, metrics)
  return { scale, x: clamped.x, y: clamped.y }
}

/**
 * Prevents mobile browsers (especially iOS Safari) from hijacking two-finger pinch gestures on an image stage
 * into page-level zoom or scroll cancellation, and forwards trackpad pinch (`wheel` with `ctrlKey`).
 */
export function guardStageGestures(
  el: HTMLElement,
  opts: {
    isZoomed: () => boolean
    isVideoTarget?: (target: EventTarget | null) => boolean
    onWheelZoom: (factor: number, clientX: number, clientY: number) => void
  },
): () => void {
  const onTouchMove = (e: TouchEvent) => {
    if (opts.isVideoTarget?.(e.target)) return
    if ((e.touches.length >= 2 || opts.isZoomed()) && e.cancelable) e.preventDefault()
  }
  const onGesture = (e: Event) => {
    if (opts.isVideoTarget?.(e.target)) return
    if (e.cancelable) e.preventDefault()
  }
  const onWheel = (e: WheelEvent) => {
    if (opts.isVideoTarget?.(e.target)) return
    if (!e.deltaY || !Number.isFinite(e.deltaY) || e.defaultPrevented || e.altKey || e.metaKey) return
    if (!e.ctrlKey && Math.abs(e.deltaX) > Math.abs(e.deltaY)) return
    if (e.cancelable) e.preventDefault()
    opts.onWheelZoom(wheelZoomFactor(e), e.clientX, e.clientY)
  }
  el.addEventListener('touchmove', onTouchMove, { passive: false })
  el.addEventListener('gesturestart', onGesture, { passive: false })
  el.addEventListener('gesturechange', onGesture, { passive: false })
  el.addEventListener('wheel', onWheel, { passive: false })
  return () => {
    el.removeEventListener('touchmove', onTouchMove)
    el.removeEventListener('gesturestart', onGesture)
    el.removeEventListener('gesturechange', onGesture)
    el.removeEventListener('wheel', onWheel)
  }
}
