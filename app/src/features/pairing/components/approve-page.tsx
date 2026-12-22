import { ChevronRight, MonitorSmartphone, ScanLine, SearchX } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useState, type ReactNode } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { Spinner } from '@/components/ui/indicators'
import { Input } from '@/components/ui/input'
import { ink, look } from '@/components/ui/intents'
import { codeInk } from '@/components/ui/pair-code'
import { Loading } from '@/components/ui/skeleton'
import { useNow } from '@/lib/use-now'
import { forgetFind, useFindRequest, useOwnPairedDaemons, type FindResult, type FoundRequest } from '../api/use-approve-request'
import { formatShortCode, isWholeShortCode, parseApproveLink, type RequestLookup, type RequestTicket } from '../model/request-link'
import { askedAgo, needsDigits, sourceWords } from '../model/source'
import { ApproveReview, Decided, type Decision } from './approve-review'
import { CloseButton } from './close-button'
import { QrScanner } from './qr-scanner'

/**
 * "Approve a device" on a paired phone (pairing by request). Opened by a request's QR (`ticket`): its review at
 * once. Else the entry (option A): one big code field, its dash put in as typed, "Scan a QR instead", Find; the
 * request found shows under it in one line (option C: device, where from, address, match code), one tap into the
 * review. A request is looked up on each of this device's own daemons, never at an address the QR names.
 */
export function ApprovePage({ ticket, onDone }: { ticket: RequestTicket | null; onDone: () => void }) {
  const [lookup, setLookup] = useState<RequestLookup | null>(ticket ? { ticket } : null)
  const [reviewing, setReviewing] = useState(!!ticket)
  const [decided, setDecided] = useState<Decision | null>(null)
  const result = useFindRequest(lookup)
  const daemons = useOwnPairedDaemons()
  const queryClient = useQueryClient()

  if (decided) return <Decided {...decided} onDone={onDone} />
  if (!daemons.length) return <NotPairedHere scanned={!!ticket} />
  if (reviewing && lookup) {
    if (result.found)
      return (
        <ApproveReview
          key={result.found.view.id}
          found={result.found}
          onDone={onDone}
          onDecided={(decision) => {
            setDecided(decision)
            setLookup(null)
            forgetFind(queryClient, lookup)
          }}
        />
      )
    if (result.pending) return <Loading />
    return (
      <Centered>
        <NotFound result={result} />
        <Button
          className="self-start"
          variant="secondary"
          onClick={() => {
            setReviewing(false)
            setLookup(null)
          }}
        >
          Type a code instead
        </Button>
      </Centered>
    )
  }
  return (
    <Entry
      result={lookup && 'shortCode' in lookup ? result : null}
      onLookup={setLookup}
      onScanned={(scanned) => {
        setLookup({ ticket: scanned })
        setReviewing(true)
      }}
      onReview={() => setReviewing(true)}
      onClose={onDone}
    />
  )
}

function Centered({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-1 justify-center overflow-y-auto p-4 sm:p-6">
      <div className="flex h-fit w-full max-w-md flex-col gap-3 wrap-anywhere">{children}</div>
    </div>
  )
}

/** No daemon here: this phone's app at another address (an installed app at the public address, a tailnet name
 *  rather than a LAN address) opened the QR. Its daemons are where it is paired. */
function NotPairedHere({ scanned }: { scanned: boolean }) {
  return (
    <Centered>
      <EmptyState title="This device is not paired here">
        {scanned
          ? 'Open muxtower where this phone is paired, then Approve a device › Scan a QR instead, or type the short code the other screen shows beside its QR.'
          : 'Only a paired device can let another one in.'}
      </EmptyState>
    </Centered>
  )
}

function NotFound({ result }: { result: FindResult }) {
  return (
    <>
      <EmptyState icon={<SearchX />} title="No request waits with that code">
        It may have expired, or been answered. Ask the other screen for a new code.
      </EmptyState>
      {result.failed.map(({ daemon, error }) => (
        <Banner key={daemon.id} tone="warning">
          {daemon.name} could not look: {error.message}
        </Banner>
      ))}
    </>
  )
}

function Entry({
  result,
  onLookup,
  onScanned,
  onReview,
  onClose,
}: {
  result: FindResult | null
  onClose: () => void
  onLookup: (lookup: RequestLookup | null) => void
  onScanned: (ticket: RequestTicket) => void
  onReview: () => void
}) {
  const [code, setCode] = useState('')
  const [scanning, setScanning] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const whole = isWholeShortCode(code)
  const scanned = useCallback(
    (text: string) => {
      const found = parseApproveLink(text)
      if (found) onScanned(found)
      else setProblem('That QR is not a pairing request. Scan the one beside the short code.')
    },
    [onScanned],
  )

  return (
    <Centered>
      <Card className="flex flex-col gap-4">
        <div className="flex items-start gap-2">
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <h1 className={ink.title}>Approve a device</h1>
            <p className={ink.hint}>Type the code the other screen shows beside its QR.</p>
          </div>
          <CloseButton onClose={onClose} />
        </div>
        {scanning ? (
          <>
            <QrScanner onResult={scanned} />
            <Button variant="outline" onClick={() => setScanning(false)}>
              Type the code instead
            </Button>
          </>
        ) : (
          <form
            className="flex flex-col gap-3"
            onSubmit={(e) => {
              e.preventDefault()
              if (whole) onLookup({ shortCode: code })
            }}
          >
            <Input
              aria-label="The other screen's code"
              placeholder="XXXX-XXXX"
              code="big"
              autoCapitalize="characters"
              autoComplete="off"
              autoCorrect="off"
              spellCheck={false}
              value={code}
              onChange={(e) => {
                const next = formatShortCode(e.target.value)
                setCode(next)
                setProblem(null)
                // A whole code is looked up at once (option C); a changed one forgets the last.
                onLookup(isWholeShortCode(next) ? { shortCode: next } : null)
              }}
            />
            <div className="flex gap-2">
              <Button type="button" variant="outline" className="flex-1" onClick={() => setScanning(true)}>
                <ScanLine /> Scan a QR instead
              </Button>
              <Button type="submit" className="flex-1" disabled={!whole}>
                Find
              </Button>
            </div>
          </form>
        )}
        {problem ? <Banner tone="warning">{problem}</Banner> : null}
        {result && !scanning ? <Preview result={result} onReview={onReview} /> : null}
        {!result && !scanning ? <p className={ink.meta}>Letters and digits only; no O, I, 0 or 1, so nothing is mistaken.</p> : null}
      </Card>
    </Centered>
  )
}

/** The request a typed code found, in one line: one tap opens its review. */
function Preview({ result, onReview }: { result: FindResult; onReview: () => void }) {
  if (result.pending)
    return (
      <p className={`${ink.meta} flex items-center gap-1.5`} aria-live="polite">
        <Spinner className="size-3" /> Looking on your daemons…
      </p>
    )
  if (!result.found) return <NotFound result={result} />
  return <FoundLine found={result.found} onReview={onReview} />
}

function FoundLine({ found, onReview }: { found: FoundRequest; onReview: () => void }) {
  const now = useNow(30_000)
  const { view, host } = found
  const source = sourceWords(view.source_kind)
  return (
    <div className="flex flex-col gap-1.5" aria-live="polite">
      <span className={ink.meta}>Found at {host.name}</span>
      <Button
        variant="plain"
        className={`${look.frame} flex items-center gap-3 p-3 text-left`}
        onClick={onReview}
        aria-label={`Review “${view.device_name}”`}
      >
        <MonitorSmartphone aria-hidden className="size-6 shrink-0" />
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className={ink.strong}>{view.device_name}</span>
          <span className={source.tone === 'info' ? ink.meta : source.tone === 'warning' ? ink.noteWarning : ink.noteDanger}>
            {source.short} · {view.source} · asked {askedAgo(view.created_at, now)}
          </span>
        </div>
        {needsDigits(view.source_kind) ? null : (
          <div className="flex flex-col items-end">
            <span className={ink.meta}>match</span>
            <span className={codeInk.short}>{view.match_code}</span>
          </div>
        )}
        <ChevronRight aria-hidden className="size-4 shrink-0" />
      </Button>
    </div>
  )
}
