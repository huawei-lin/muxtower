import { KeyRound, RefreshCw } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Disclosure } from '@/components/ui/disclosure'
import { Spinner } from '@/components/ui/indicators'
import { ink } from '@/components/ui/intents'
import { QrCode, codeInk, pageTitleLarge } from '@/components/ui/pair-code'
import { Loading } from '@/components/ui/skeleton'
import { ApiError } from '@/lib/api/client'
import type { Daemon } from '@/lib/daemons/types'
import { useNow } from '@/lib/use-now'
import { isLimited, retryAfterOf, useRequestAnswer, useWaitingRequest } from '../api/use-waiting-request'
import type { HeldRequest } from '../model/held-request'
import { buildApproveLink } from '../model/request-link'
import { clockLeft } from '../model/source'
import { guessDeviceName } from '../pair-link'
import { PairCodeForm } from './pair-code-form'

/** Where a paired phone approves a device: said on the waiting page, so the owner finds it. */
const WHERE = 'muxtower › List options › Approve a device (or Settings › Machines › Phones and browsers)'

/** A daemon that takes no requests: 409 says so; 404 or 405, one from before pairing by request. */
const NO_REQUESTS = [404, 405, 409]

const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

const waitWords = (error: unknown) => `${retryAfterOf(error)} s`

/**
 * What a browser that is not paired shows at the daemon's address (pairing by request, `docs/design.md`): a
 * request made at once, its short code first and large (a car's screen: nothing to type there), "check the phone
 * shows 4827", and a QR beside it for a phone's camera. It waits for the answer (`useRequestAnswer`), and once
 * allowed claims each code, so the session list takes its place. Denied or expired: a new code on a tap. A
 * daemon that cannot take requests gets `fallback`, the pairing code form: 409 (none paired yet, or turned off),
 * or 404/405 (a daemon older than pairing by request).
 */
export function WaitingPage({ daemon, fallback }: { daemon: Daemon; fallback: ReactNode }) {
  const [round, setRound] = useState(0)
  const [deviceName] = useState(guessDeviceName)
  const request = useWaitingRequest(daemon, round, deviceName)
  const again = () => setRound((r) => r + 1)

  if (request.error instanceof ApiError && NO_REQUESTS.includes(request.error.status)) return <>{fallback}</>
  return (
    <div className="flex min-w-0 flex-1 justify-center overflow-y-auto p-4 md:p-8" data-component="pair waiting">
      <div className="flex h-fit w-full max-w-5xl min-w-0 flex-col gap-4 wrap-anywhere md:my-auto">
        {request.data ? (
          <Waiting key={request.data.id} daemon={daemon} request={request.data} onNewCode={again} />
        ) : request.error ? (
          <>
            <Banner tone="error">
              This browser could not ask {daemon.name} to pair: {messageOf(request.error)}
            </Banner>
            <Button className="self-start" onClick={() => void request.refetch()}>
              <RefreshCw /> Try again
            </Button>
          </>
        ) : isLimited(request.failureReason) ? (
          <Banner tone="warning">
            Too many pairing requests wait at {daemon.name}. Asking again in {waitWords(request.failureReason)}.
          </Banner>
        ) : (
          <Loading />
        )}
        <OtherWays daemon={daemon} />
      </div>
    </div>
  )
}

function Waiting({ daemon, request, onNewCode }: { daemon: Daemon; request: HeldRequest; onNewCode: () => void }) {
  const answer = useRequestAnswer(daemon, request)
  const now = useNow(1000)
  const left = Date.parse(request.expires_at) - now
  const outcome = answer.data
  const gone = answer.error instanceof ApiError && (answer.error.status === 404 || answer.error.status === 401)
  const expired = gone || (left <= 0 && outcome?.state !== 'allowed')

  if (outcome?.state === 'denied')
    return <Ended title="The phone said no" onNewCode={onNewCode} text="The request was denied. Ask again with a new code." />
  if (expired) return <Ended title="This code expired" onNewCode={onNewCode} text="Codes last five minutes. Show a new one to try again." />
  if (outcome?.state === 'allowed') {
    const failed = outcome.outcomes.filter((o) => !o.ok)
    if (failed.length === outcome.outcomes.length)
      return <Ended title="Allowed, but pairing failed" onNewCode={onNewCode} text={failed.map((o) => o.message).join(' ')} />
    return (
      <p className={`${ink.body} flex items-center gap-2`}>
        <Spinner /> Allowed. Opening your sessions…
      </p>
    )
  }

  const link = buildApproveLink(daemon.url, request.id, request.approve_secret)
  return (
    <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
      <div className="flex min-w-0 flex-col gap-4">
        <div className="flex flex-col gap-1">
          <h1 className={pageTitleLarge}>Let this screen in from your phone</h1>
          <p className={ink.hint}>On a phone paired with {daemon.name}, scan the QR, or open Approve a device and type:</p>
        </div>
        <span className={codeInk.hero} aria-label={`Short code ${request.short_code}`}>
          {request.short_code}
        </span>
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className={ink.meta}>Then check the phone shows</span>
          <span className={codeInk.heroMatch} aria-label={`Match code ${request.match_code}`}>
            {request.match_code}
          </span>
        </div>
        <p className={`${ink.meta} flex items-center gap-1.5`} aria-live="polite">
          <Spinner className="size-3" /> Waiting for a paired phone · expires in {clockLeft(left)}
          {isLimited(answer.failureReason) ? ` · asked too often, checking again in ${waitWords(answer.failureReason)}` : ''}
        </p>
        {answer.error && !gone ? (
          <Banner tone="warning">
            Lost touch with {daemon.name}: {messageOf(answer.error)}
          </Banner>
        ) : null}
      </div>
      <div className="flex shrink-0 flex-col items-center gap-1.5">
        <QrCode text={link} label="QR code to scan with a paired phone" />
        <span className={ink.meta}>or scan this</span>
      </div>
    </div>
  )
}

function Ended({ title, text, onNewCode }: { title: string; text: string; onNewCode: () => void }) {
  return (
    <div className="flex flex-col items-start gap-3">
      <h1 className={pageTitleLarge}>{title}</h1>
      <p className={ink.hint}>{text}</p>
      <Button onClick={onNewCode}>
        <RefreshCw /> Show a new code
      </Button>
    </div>
  )
}

/** The other ways in: where the phone types the code, and the pairing code from `muxtower pair` (the old way). */
function OtherWays({ daemon }: { daemon: Daemon }) {
  const [open, setOpen] = useState(false)
  return (
    <Disclosure id="pair-other-ways" title="Other ways" open={open} onOpenChange={setOpen}>
      <div className="flex max-w-md flex-col gap-3 pt-2">
        <p className={ink.body}>Approve a device is in {WHERE}.</p>
        <p className={`${ink.label} flex items-center gap-1.5`}>
          <KeyRound className="size-4" aria-hidden /> Have a pairing code from <code className={ink.code}>muxtower pair</code>?
        </p>
        <PairCodeForm url={daemon.url} />
      </div>
    </Disclosure>
  )
}
