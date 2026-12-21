import { Check, CircleCheck, Server, X } from 'lucide-react'
import { useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { DetailItem, DetailList } from '@/components/ui/detail-list'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { ink, look } from '@/components/ui/intents'
import { codeInk } from '@/components/ui/pair-code'
import { useNow } from '@/lib/use-now'
import { useAllowRequest, useDenyRequest, useOwnPairedDaemons, type Allowed, type FoundRequest } from '../api/use-approve-request'
import { CloseButton } from './close-button'
import { askedAgo, clockLeft, needsDigits, sourceWords } from '../model/source'

const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

/**
 * The phone's review of a request it found (pairing by request, option B): a page of its own. The match code is
 * its biggest thing; where it came from in a banner toned by risk, with the daemon's own caution words; the
 * device's name as it named itself (untrusted: plain text, quoted); its address; when it asked and when it ends;
 * every daemon Allow pairs it with. Deny and Allow stay at the bottom. From the internet, the phone hides the
 * digits and asks for them typed from the other screen: Allow waits until they match.
 */
export function ApproveReview({
  found,
  onDecided,
  onDone,
}: {
  found: FoundRequest
  /** Allowed (with what it paired) or denied: the page shows `Decided` and forgets the lookup. */
  onDecided: (decision: Decision) => void
  onDone: () => void
}) {
  const { host, view } = found
  const daemons = useOwnPairedDaemons()
  const allow = useAllowRequest()
  const deny = useDenyRequest()
  const [digits, setDigits] = useState('')
  const now = useNow(1000)
  const source = sourceWords(view.source_kind)
  const typed = needsDigits(view.source_kind)
  const left = Date.parse(view.expires_at) - now
  const busy = allow.isPending || deny.isPending
  const matches = !typed || digits === view.match_code

  const others = daemons.filter((d) => d.id !== host.id)
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col" data-component="pair approve">
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-4 sm:p-6">
        <div className="mx-auto flex h-fit w-full max-w-md flex-col gap-4 wrap-anywhere">
          <div className="flex items-start gap-2">
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <span className={ink.eyebrow}>Pairing request</span>
              <h1 className={ink.title}>Allow “{view.device_name}” to pair?</h1>
            </div>
            <CloseButton onClose={onDone} />
          </div>
          <div className={`${look.panel} flex flex-col items-center gap-2 p-4`}>
            {typed ? (
              <>
                <Label htmlFor="pair-match-digits">Type the 4 digits the other screen shows</Label>
                <Input
                  id="pair-match-digits"
                  code="digits"
                  inputMode="numeric"
                  autoComplete="off"
                  maxLength={4}
                  placeholder="····"
                  value={digits}
                  disabled={busy}
                  onChange={(e) => setDigits(e.target.value.replace(/\D/g, '').slice(0, 4))}
                />
                <span className={ink.meta}>
                  {digits.length === 4 && !matches ? 'Not the same digits.' : 'Allow turns on once they match.'}
                </span>
              </>
            ) : (
              <>
                <span className={ink.meta}>Check that the other screen shows</span>
                <span className={codeInk.match} aria-label={`Match code ${view.match_code}`}>
                  {view.match_code}
                </span>
              </>
            )}
          </div>
          <Banner tone={source.tone}>
            <div className="flex flex-col gap-0.5">
              <span className={ink.strong}>{source.label}</span>
              {view.caution ? <span>{view.caution}</span> : null}
            </div>
          </Banner>
          <DetailList>
            <DetailItem label="Device">{view.device_name}</DetailItem>
            <DetailItem label="Address" code>
              {view.source}
            </DetailItem>
            <DetailItem label="Asked">
              {askedAgo(view.created_at, now)}, at {host.name} · {left > 0 ? `expires in ${clockLeft(left)}` : 'expired'}
            </DetailItem>
          </DetailList>
          <div className="flex flex-col gap-1.5">
            <span className={ink.label}>
              Allow pairs it with {daemons.length} daemon{daemons.length === 1 ? '' : 's'}
            </span>
            <div className={look.list}>
              <ul className={`${look.rows} flex flex-col`} aria-label="Daemons it pairs with">
                {[host, ...others].map((d) => (
                  <li key={d.id} className="flex items-center gap-2 px-3 py-2">
                    <Server className="size-4 shrink-0" aria-hidden />
                    <div className="flex min-w-0 flex-col">
                      <span className={ink.strong}>{d.name}</span>
                      <span className={ink.meta}>{d.id === host.id ? 'holds this request' : 'gives it a code of its own'}</span>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          </div>
          {allow.error || deny.error ? <Banner tone="error">{messageOf(allow.error ?? deny.error)}</Banner> : null}
        </div>
      </div>
      <div className={`${look.bar.top} flex justify-center px-3 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]`}>
        <div className="flex w-full max-w-md gap-2">
          <Button
            variant="outline"
            size="lg"
            className="flex-1"
            disabled={busy}
            onClick={() => deny.mutate({ host, id: view.id }, { onSuccess: () => onDecided({ name: view.device_name }) })}
          >
            <X /> Deny
          </Button>
          <Button
            variant="approve"
            size="lg"
            className="flex-1"
            disabled={busy || !matches || left <= 0}
            onClick={() => allow.mutate({ host, id: view.id }, { onSuccess: (allowed) => onDecided({ name: view.device_name, allowed }) })}
          >
            <Check /> {allow.isPending ? 'Allowing…' : 'Allow'}
          </Button>
        </div>
      </div>
    </div>
  )
}

export interface Decision {
  name: string
  /** Set when allowed; none when denied. */
  allowed?: Allowed
}

/** What the phone shows once it decided. */
export function Decided({ name, allowed, onDone }: Decision & { onDone: () => void }) {
  return (
    <div className="flex min-w-0 flex-1 justify-center overflow-y-auto p-4 sm:p-6">
      <div className="flex h-fit w-full max-w-md flex-col gap-3 wrap-anywhere">
        {allowed ? (
          <>
            <h1 className={`${ink.title} flex items-center gap-2`}>
              <CircleCheck className="size-6 shrink-0" aria-hidden /> Allowed
            </h1>
            <p className={ink.body}>
              “{name}” pairs now with {allowed.paired.join(', ')}. Each daemon gives it a token of its own, which you can revoke in Settings
              › Machines › Phones and browsers.
            </p>
            {allowed.missed.length ? (
              <Banner tone="warning">
                {allowed.missed.join(', ')} gave no code, so “{name}” is not paired there. Use Add another device for it.
              </Banner>
            ) : null}
          </>
        ) : (
          <>
            <h1 className={ink.title}>Denied</h1>
            <p className={ink.body}>“{name}” is told no. Nothing was paired.</p>
          </>
        )}
        <Button className="self-start" onClick={onDone}>
          Done
        </Button>
      </div>
    </div>
  )
}
