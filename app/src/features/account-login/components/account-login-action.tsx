import { Fragment, useState, type FormEvent } from 'react'
import { QueryState } from '@/components/query-state'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { CopyButton } from '@/components/ui/copy-button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { ink, look } from '@/components/ui/intents'
import { TextLink } from '@/components/ui/text-link'
import {
  MAX_LOGIN_INPUT,
  useAccountLoginScreen,
  useSendAccountLoginCode,
  useStartAccountLogin,
  type LoginTarget,
} from '../api/use-account-login'

export function AccountLoginAction({ target, available = true }: { target: LoginTarget; available?: boolean }) {
  const start = useStartAccountLogin(target)
  const [attemptId, setAttemptId] = useState<string>()
  return (
    <>
      {available ? (
        <Button
          size="sm"
          variant="outline"
          disabled={start.isPending}
          onClick={() =>
            start.mutate(undefined, {
              onSuccess: ({ id }) => setAttemptId(id),
            })
          }
        >
          {start.isPending ? 'Opening…' : 'Log in'}
        </Button>
      ) : null}
      {start.error ? <Banner tone="error">{start.error.message}</Banner> : null}
      {attemptId ? <AccountLogin key={attemptId} target={target} attemptId={attemptId} onClose={() => setAttemptId(undefined)} /> : null}
    </>
  )
}

function AccountLogin({ target, attemptId, onClose }: { target: LoginTarget; attemptId: string; onClose: () => void }) {
  const screen = useAccountLoginScreen(target, attemptId)
  const status = screen.data?.status
  if (status) {
    const success = status === 'present'
    return (
      <Banner tone={success ? 'info' : 'error'}>
        {success ? 'Login is ready.' : screen.data?.timed_out ? 'Login timed out.' : `Login did not succeed. The login is ${status}.`}
      </Banner>
    )
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        title={`Log in to ${target.account}`}
        description="Open the sign-in link from the terminal. If you receive a code, paste it below."
      >
        <QueryState query={screen}>
          {({ screen: output }) => (
            <pre className={`${ink.code} ${look.frame} max-h-64 overflow-auto whitespace-pre-wrap p-2`}>
              <LoginOutput text={output ?? ''} />
            </pre>
          )}
        </QueryState>
        <LoginCodeForm target={target} attemptId={attemptId} disabled={!screen.data || screen.isError} />
      </DialogContent>
    </Dialog>
  )
}

function LoginOutput({ text }: { text: string }) {
  return text.split(/(https:\/\/[^\s<>"']+)/g).map((part, index) => {
    if (index % 2 === 0 || !URL.canParse(part)) return part
    // A long-press on a long link is awkward on a phone: copying is one tap.
    return (
      <Fragment key={index}>
        <TextLink href={part} target="_blank" rel="noreferrer">
          {part}
        </TextLink>{' '}
        <CopyButton text={part} label="Copy the sign-in link" />
      </Fragment>
    )
  })
}

function LoginCodeForm({ target, attemptId, disabled }: { target: LoginTarget; attemptId: string; disabled: boolean }) {
  const send = useSendAccountLoginCode(target, attemptId)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string>()

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    event.stopPropagation()
    if (pending || disabled) return
    const form = event.currentTarget
    const code = String(new FormData(form).get('code') ?? '').trim()
    if (!code) return
    form.reset()
    setError(undefined)
    setPending(true)
    try {
      await send(code)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not send the code.')
    } finally {
      setPending(false)
    }
  }

  return (
    <form onSubmit={submit} autoComplete="off" className="flex flex-col gap-2">
      <div className="flex gap-2">
        <Input
          aria-label="Login code"
          placeholder="Paste login code"
          name="code"
          type="password"
          autoComplete="off"
          required
          maxLength={MAX_LOGIN_INPUT}
          disabled={disabled || pending}
        />
        <Button type="submit" disabled={disabled || pending}>
          {pending ? 'Sending…' : 'Send code'}
        </Button>
      </div>
      {error ? <Banner tone="error">{error}</Banner> : null}
    </form>
  )
}
