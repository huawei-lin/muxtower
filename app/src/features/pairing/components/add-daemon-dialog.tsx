import { Camera, Link2, KeyRound } from 'lucide-react'
import { type ReactNode, useCallback, useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'

import { useNavigate } from '@tanstack/react-router'
import { useApproveHandoff } from '../model/approve-handoff'
import { parseApproveLink } from '../model/request-link'
import { parsePairLink, type PairTarget } from '../pair-link'
import { PairEntry } from './pair-entry'
import { PairClaim } from './pair-claim'
import { QrScanner } from './qr-scanner'

import { tab } from '@/components/ui/list-row'
import { look } from '@/components/ui/intents'

type Mode = 'scan' | 'link' | 'code'

/** Add a daemon by scanning a pairing QR, pasting a pairing link, or typing a daemon URL + one-time code. */
export function AddDaemonDialog({
  open,
  onOpenChange,
  initialUrl,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  initialUrl?: string
}) {
  const [mode, setMode] = useState<Mode>(initialUrl ? 'code' : 'scan')
  const [targets, setTargets] = useState<PairTarget[] | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [link, setLink] = useState('')
  const navigate = useNavigate()
  const accept = useCallback(
    (text: string) => {
      // A pairing request's QR (another screen asking in): its review, on the approve page.
      const ticket = parseApproveLink(text)
      if (ticket) {
        useApproveHandoff.getState().hand(ticket)
        onOpenChange(false)
        void navigate({ to: '/pair/approve' })
        return
      }
      const found = parsePairLink(text)
      if (found.length) {
        setTargets(found)
        setLink('')
        setProblem(null)
      } else setProblem('That is not a muxtower pairing link.')
    },
    [navigate, onOpenChange],
  )

  const close = (next: boolean) => {
    onOpenChange(next)
    if (!next) {
      setTargets(null)
      setLink('')
      setProblem(null)
    }
  }

  const tabFor = (value: Mode, icon: ReactNode, label: string) => (
    <Button
      variant="plain"
      role="tab"
      aria-selected={mode === value}
      onClick={() => {
        setProblem(null)
        setMode(value)
      }}
      className={tab()}
    >
      {icon}
      {label}
    </Button>
  )

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent title="Add a daemon" description="Enter a code from muxtower pair or use a link from another device.">
        {targets ? (
          <PairClaim targets={targets} onDone={() => close(false)} />
        ) : (
          <>
            <div role="tablist" className={`${look.panel} flex gap-1 p-1`}>
              {tabFor('scan', <Camera />, 'Scan')}
              {tabFor('link', <Link2 />, 'Link')}
              {tabFor('code', <KeyRound />, 'Code')}
            </div>
            {problem ? <Banner tone="warning">{problem}</Banner> : null}
            {mode === 'scan' ? <QrScanner onResult={accept} /> : null}
            {mode === 'link' ? (
              <form
                className="flex flex-col gap-3"
                onSubmit={(e) => {
                  e.preventDefault()
                  accept(link)
                }}
              >
                <Input
                  type="password"
                  autoComplete="off"
                  placeholder="https://…/pair#…"
                  value={link}
                  onChange={(e) => setLink(e.target.value)}
                  aria-label="Pairing link"
                />
                <Button type="submit">Continue</Button>
              </form>
            ) : null}
            {mode === 'code' ? <PairEntry initialUrl={initialUrl} onNext={(target) => setTargets([target])} /> : null}
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
