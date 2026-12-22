import { X } from 'lucide-react'
import { Button } from '@/components/ui/button'

/** Leaves the approve page without deciding (the request waits on until it expires). */
export function CloseButton({ onClose }: { onClose: () => void }) {
  return (
    <Button variant="ghost" size="icon" aria-label="Close" onClick={onClose}>
      <X />
    </Button>
  )
}
