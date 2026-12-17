import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input, Textarea } from '@/components/ui/input'
import { ink } from '@/components/ui/intents'
import { Label } from '@/components/ui/label'
import { pairAddress } from '@/lib/reach'
import type { PairTarget } from '../pair-link'

/** A changed destination always requires entering the code again. */
export function PairEntry({ initialUrl, onNext }: { initialUrl?: string; onNext: (target: PairTarget) => void }) {
  const [address, setAddress] = useState(() => pairAddress(initialUrl ?? '', location).url)
  const [sensitive, setSensitive] = useState(false)
  const [code, setCode] = useState('')
  const { url, problem } = pairAddress(address, location)
  return (
    <form
      className="flex w-full min-w-0 flex-col gap-3 text-left wrap-anywhere"
      onSubmit={(e) => {
        e.preventDefault()
        if (!problem && code.trim()) onNext({ url, code: code.trim() })
      }}
    >
      <Label>
        Daemon URL
        <Textarea
          rows={2}
          className="field-sizing-content wrap-anywhere"
          inputMode="url"
          autoCapitalize="off"
          spellCheck={false}
          required
          placeholder="https://daemon.example"
          value={address}
          onChange={(e) => {
            // A link pasted into the wrong field can carry a code or credentials.
            const hide = /[@?#]/.test(e.target.value)
            setSensitive(hide)
            setAddress(hide ? '' : e.target.value)
            setCode('')
          }}
        />
      </Label>
      {url && url !== address.trim() && <p className={ink.hint}>Pair with {url}</p>}
      {(address || sensitive) && problem && (
        <p role="alert" className={ink.danger}>
          {problem}
        </p>
      )}
      <Label>
        Pairing code
        <Input
          required
          type="password"
          autoComplete="one-time-code"
          disabled={!!problem}
          value={code}
          onChange={(e) => setCode(e.target.value)}
          className={ink.readout}
        />
      </Label>
      <Button type="submit" disabled={!!problem || !code.trim()}>
        Continue
      </Button>
    </form>
  )
}
