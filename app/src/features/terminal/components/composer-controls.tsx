import { Camera, CornerDownLeft, FilePlus, ImagePlus, SendHorizontal } from 'lucide-react'
import type { RefObject } from 'react'
import { Button } from '@/components/ui/button'
import { ToolbarButton, ToolbarPill } from '@/components/ui/composer-toolbar'
import { FilePicker } from '@/components/ui/file-picker'
import { keepFocus } from '@/components/ui/gesture'
import { Spinner } from '@/components/ui/indicators'

/** Where the composer offers to add things, decided by what the device can do and what the session takes,
 *  never by the width: `photos`, one tap in the toolbar to the photo library (where the session takes
 *  pictures); `camera`, in the + panel, on a touch device (a finger: a phone or tablet has one); `file`, in
 *  the + panel, always (pasting and dropping work too). */
export function attachChoices({ touch, images }: { touch: boolean; images: boolean }) {
  return { photos: images, camera: images && touch, file: true }
}

export type AttachRefs = {
  photos: RefObject<HTMLInputElement | null>
  camera: RefObject<HTMLInputElement | null>
  file: RefObject<HTMLInputElement | null>
}

/** The composer's three unseen pickers: the photo library (photos and videos), the camera, any file. */
export function AttachPickers({ refs, onPicked }: { refs: AttachRefs; onPicked: (files: FileList | null) => void }) {
  const pickers = [
    { key: 'photos', ref: refs.photos, accept: 'image/*,video/*' },
    { key: 'camera', ref: refs.camera, accept: 'image/*', capture: 'environment' as const },
    { key: 'file', ref: refs.file },
  ]
  return (
    <>
      {pickers.map(({ key, ref, accept, capture }) => (
        <FilePicker
          key={key}
          ref={ref}
          data-picker={key}
          accept={accept}
          capture={capture}
          multiple={key !== 'camera'}
          onChange={(e) => {
            onPicked(e.target.files)
            e.target.value = ''
          }}
        />
      ))}
    </>
  )
}

/** Photos, in the toolbar: one tap opens the photo picker. */
export function PhotoButton({ picker }: { picker: RefObject<HTMLInputElement | null> }) {
  return (
    <ToolbarButton
      aria-label="Add photos"
      title="Add photos or videos (or paste or drop files in the box)"
      onPointerDown={keepFocus} // keep the phone keyboard as it is
      onClick={() => picker.current?.click()}
    >
      <ImagePlus />
    </ToolbarButton>
  )
}

/** The rarer ways to add something, in the + panel under the keys: the camera (a touch device) and any file. */
export function PanelAttach({ refs, camera }: { refs: AttachRefs; camera: boolean }) {
  return (
    <div className="flex gap-2">
      {camera ? (
        <Button variant="secondary" size="sm" onPointerDown={keepFocus} onClick={() => refs.camera.current?.click()}>
          <Camera /> Camera
        </Button>
      ) : null}
      <Button variant="secondary" size="sm" onPointerDown={keepFocus} onClick={() => refs.file.current?.click()}>
        <FilePlus /> File
      </Button>
    </div>
  )
}

/** Send: the agent's suggestion (`offered`) on an empty box; "Uploading…" while files are on their way
 *  (pressed, the message goes once they are up: `waiting`), on a phone (`narrow`) its spinner alone, so the
 *  toolbar keeps its room. */
export function SendButton({
  offered,
  uploading,
  waiting,
  disabled,
  narrow = false,
}: {
  offered: string | null
  uploading: boolean
  waiting: boolean
  disabled: boolean
  narrow?: boolean
}) {
  if (uploading && !offered) {
    const Uploading = narrow ? ToolbarButton : ToolbarPill
    return (
      <Uploading
        type="submit"
        variant="primary"
        aria-label={waiting ? 'Uploading…, sends when done' : 'Uploading…'}
        title="Sends once the files are uploaded"
        aria-pressed={waiting}
      >
        <Spinner />
        {narrow ? null : 'Uploading…'}
      </Uploading>
    )
  }
  return (
    <ToolbarButton
      type="submit"
      variant="primary"
      aria-label={offered ? `Send suggestion: ${offered}` : 'Send'}
      title={offered ? `Send suggestion: ${offered}` : undefined}
      disabled={disabled}
    >
      {offered ? <CornerDownLeft /> : <SendHorizontal />}
    </ToolbarButton>
  )
}
