import { ChevronLeft, ChevronRight, Download } from 'lucide-react'
import { useEffectEvent, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Button } from './button'
import { Dialog, DialogContent } from './dialog'
import { prepareStageImage, savePreparedImage, type PreparedImage } from './image-save'
import { bindStage } from './image-stage'
import { ink } from './intents'

function Stage({ go, onLongPress, children }: { go: (by: number) => void; onLongPress: () => void; children: ReactNode }) {
  const stage = useRef<HTMLDivElement>(null)
  const swipe = useEffectEvent(go)
  const hold = useEffectEvent(onLongPress)
  useLayoutEffect(() => bindStage(stage.current!, swipe, hold), [])

  return (
    <div
      ref={stage}
      data-testid="image-stage"
      className="flex size-full touch-pan-y touch-pinch-zoom items-center justify-center overflow-hidden select-none has-[img]:touch-none"
    >
      <div className="flex size-full items-center justify-center [&_img]:max-h-full [&_img]:max-w-full [&_img]:object-contain [&_img]:[-webkit-touch-callout:none] [&_video]:max-h-full">
        {children}
      </div>
    </div>
  )
}

/**
 * Pictures and videos shown large, one at a time, in a dialog: `count` of them, `index` the one shown, each
 * drawn by `slide(i)` (an <img>, or a `VideoPlayer`). ←/→ (and the arrows on screen with a mouse) or a swipe
 * go to the previous or next, "3 / 7" says where; a mouse wheel, two-finger pinch, trackpad pinch, or double tap (or
 * double click) zooms a picture in, and the zoomed picture follows a drag; a touch long-press offers to save
 * the picture; Esc or a tap outside closes. A video is the browser's own player: a tap on it is the player's
 * (never captured, never a zoom), a drag along its controls scrubs rather than swipes, and it pauses when
 * the viewer moves on or closes. Its pointer events stay in it: a swipe here never turns the page's views
 * or goes back.
 */
export function ImageViewer({
  count,
  index,
  onIndexChange,
  onClose,
  title,
  description,
  slide,
}: {
  count: number
  index: number | null // null: closed
  onIndexChange: (index: number) => void
  onClose: () => void
  title: (index: number) => string
  description?: (index: number) => ReactNode
  slide: (index: number) => ReactNode
}) {
  const open = index !== null && count > 0
  const at = Math.min(Math.max(index ?? 0, 0), Math.max(count - 1, 0))
  const frame = useRef<HTMLDivElement>(null)
  const prepared = useRef<PreparedImage | null>(null)
  const [saveOpen, setSaveOpen] = useState(false)
  const pause = () => frame.current?.querySelector('video')?.pause()
  const go = (by: number) => {
    const next = at + by
    if (next < 0 || next >= count) return
    pause()
    setSaveOpen(false)
    prepared.current = null
    onIndexChange(next)
  }

  const openSaveMenu = () => {
    navigator.vibrate?.(10)
    prepared.current = null
    void prepareStageImage(frame.current, title(at)).then((item) => {
      prepared.current = item
    })
    setSaveOpen(true)
  }

  const saveCurrent = () => {
    setSaveOpen(false)
    const ready = prepared.current
    if (ready) return void savePreparedImage(ready)
    void prepareStageImage(frame.current, title(at)).then((item) => (item ? savePreparedImage(item) : undefined))
  }

  return (
    <Dialog open={open} onOpenChange={(o) => (o ? undefined : (pause(), setSaveOpen(false), (prepared.current = null), onClose()))}>
      {open ? (
        <DialogContent
          title={title(at)}
          description={description?.(at)}
          className="sm:max-w-5xl"
          onEscapeKeyDown={(e) => {
            if (!saveOpen) return
            e.preventDefault()
            setSaveOpen(false)
          }}
          onKeyDown={(e) => {
            if (e.defaultPrevented || e.target instanceof HTMLVideoElement || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return
            if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return
            e.preventDefault()
            go(e.key === 'ArrowRight' ? 1 : -1)
          }}
        >
          <div ref={frame} className="relative flex h-[70dvh] min-h-0 shrink items-center justify-center">
            <Stage key={at} go={go} onLongPress={openSaveMenu}>
              {slide(at)}
            </Stage>
            {saveOpen ? (
              <div
                role="menu"
                aria-label="Image actions"
                className="absolute inset-0 z-20 flex items-end justify-center rounded-md bg-overlay p-4"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation()
                  if (e.target === e.currentTarget) setSaveOpen(false)
                }}
              >
                <div className="flex w-full max-w-xs flex-col gap-2 rounded-lg border border-border bg-surface p-2 shadow-card">
                  <Button variant="primary" className="w-full" onClick={saveCurrent}>
                    <Download aria-hidden /> Save image
                  </Button>
                  <Button variant="secondary" className="w-full" onClick={() => setSaveOpen(false)}>
                    Cancel
                  </Button>
                </div>
              </div>
            ) : null}
            {count > 1 ? (
              <>
                <Button
                  variant="secondary"
                  size="icon"
                  aria-label="Previous"
                  disabled={at === 0}
                  onClick={() => go(-1)}
                  className="absolute left-1 hidden pointer-fine:inline-flex"
                >
                  <ChevronLeft />
                </Button>
                <Button
                  variant="secondary"
                  size="icon"
                  aria-label="Next"
                  disabled={at === count - 1}
                  onClick={() => go(1)}
                  className="absolute right-1 hidden pointer-fine:inline-flex"
                >
                  <ChevronRight />
                </Button>
              </>
            ) : null}
          </div>
          {count > 1 ? (
            <p className={`${ink.meta} ${ink.count} text-center`} aria-live="polite">
              {at + 1} / {count}
            </p>
          ) : null}
        </DialogContent>
      ) : null}
    </Dialog>
  )
}
