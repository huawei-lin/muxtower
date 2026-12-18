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

export interface StageMetrics {
  stageWidth: number
  stageHeight: number
  stageCenterX: number
  stageCenterY: number
  contentWidth: number
  contentHeight: number
}

/** Measures the viewport stage and untransformed content box for focal-point zooming and pan clamping. */
export function measureStage(stage: HTMLElement, image: HTMLImageElement, scale: number): StageMetrics {
  const rect = stage.getBoundingClientRect()
  const box = image.getBoundingClientRect()
  // object-contain may leave space inside the element. Only the painted pixels can cover the stage.
  let width = box.width / scale
  let height = box.height / scale
  if (image.naturalWidth && image.naturalHeight) {
    const ratio = Math.min(width / image.naturalWidth, height / image.naturalHeight)
    width = image.naturalWidth * ratio
    height = image.naturalHeight * ratio
  }
  return {
    stageWidth: rect.width,
    stageHeight: rect.height,
    stageCenterX: rect.left + rect.width / 2,
    stageCenterY: rect.top + rect.height / 2,
    contentWidth: width,
    contentHeight: height,
  }
}

/** Clamps pan translation so a zoomed image cannot be dragged out of the stage when layout sizes are known. */
export function clampPan(scale: number, x: number, y: number, metrics: StageMetrics): { x: number; y: number } {
  if (scale <= MIN_ZOOM) return { x: 0, y: 0 }
  const { stageWidth, stageHeight, contentWidth, contentHeight } = metrics
  if (stageWidth <= 0 || stageHeight <= 0 || contentWidth <= 0 || contentHeight <= 0) return { x: 0, y: 0 }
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
  metrics: StageMetrics,
): ZoomTransform {
  const scale = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, nextScale))
  if (scale <= MIN_ZOOM) return IDENTITY_ZOOM
  const u = (startFocal.x - metrics.stageCenterX - base.x) / base.scale
  const v = (startFocal.y - metrics.stageCenterY - base.y) / base.scale
  const rawX = currentFocal.x - metrics.stageCenterX - scale * u
  const rawY = currentFocal.y - metrics.stageCenterY - scale * v
  const clamped = clampPan(scale, rawX, rawY, metrics)
  return { scale, x: clamped.x, y: clamped.y }
}
