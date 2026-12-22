import * as Dialog from '@radix-ui/react-dialog'
import type { ReactNode } from 'react'
import { useBackLayer } from './back-stack'
import { escapeForPopup } from './dialog'

/** A trailing overlay keeps the terminal at its existing size and focus inside the question. */
export function SidePanel({
  open,
  onOpenChange,
  label,
  children,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  label: string
  children: ReactNode
}) {
  useBackLayer(open, () => onOpenChange(false))
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[80] bg-overlay" />
        <Dialog.Content
          aria-describedby={undefined}
          onEscapeKeyDown={(e) => {
            if (escapeForPopup(e.target)) e.preventDefault()
          }}
          data-component="side-chat"
          className="fixed inset-y-0 right-0 z-[80] flex w-full flex-col border-l border-border bg-bg pt-[env(safe-area-inset-top)] shadow-card sm:max-w-md"
        >
          <Dialog.Title className="sr-only">{label}</Dialog.Title>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
