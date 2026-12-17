import { AccountLoginAction } from '@/features/account-login'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ApiError } from '@/lib/api/client'
import type { ConflictResponse } from '@/lib/api/types'
import { shortenHome } from '@/lib/folder-paths'

function missingDirectoryPath(detail: string): string | null {
  const match = /^directory does not exist:\s*(.+)$/i.exec(detail.trim())
  return match?.[1] ?? null
}

export function SessionLaunchError({
  error,
  conflict,
  message,
  daemonId,
  node,
  home,
  onCreateDirectory,
  onDismissCreateDirectory,
  failureTarget,
}: {
  error?: Error
  conflict?: ConflictResponse | null
  message?: string | null
  daemonId?: string
  node?: string | null
  home?: string | null
  onCreateDirectory?: () => void
  onDismissCreateDirectory?: () => void
  failureTarget?: (sessionId: string) => { daemonId: string; node?: string | null } | undefined
}) {
  const typed = conflict ?? (error instanceof ApiError ? error.conflict : undefined)
  const text = message ?? error?.message ?? typed?.detail
  const login = typed?.login
  const command = login?.login_command
  const canLogin = typed?.code === 'agent_login_missing' || typed?.code === 'agent_login_expired'
  if (!text) return null
  if (typed?.code === 'directory_missing' && onCreateDirectory) {
    const path = missingDirectoryPath(text)
    const shown = path ? shortenHome(path, home ?? null) : null
    return (
      <Banner tone="warning">
        <div className="flex flex-col items-start gap-2">
          <p>
            {shown ? (
              <>
                Directory <code className="break-all">{shown}</code> does not exist. Create it and start the session?
              </>
            ) : (
              <>{text}. Create it and start the session?</>
            )}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" onClick={onCreateDirectory}>
              Create directory &amp; start
            </Button>
            {onDismissCreateDirectory ? (
              <Button size="sm" variant="outline" onClick={onDismissCreateDirectory}>
                Cancel
              </Button>
            ) : null}
          </div>
        </div>
      </Banner>
    )
  }
  if (typed?.recovery) {
    return (
      <Banner tone="error">
        <div className="flex flex-col gap-1">
          <p>{text}</p>
          <ul>
            {typed.recovery.failures.map(({ session_id, error }) => (
              <li key={session_id}>
                {session_id} · {error.login ? <SessionLaunchError conflict={error} {...failureTarget?.(session_id)} /> : error.detail}
              </li>
            ))}
          </ul>
        </div>
      </Banner>
    )
  }
  // An agent that exited as it started: what it said, line by line, as it said it.
  if (!command)
    return (
      <Banner tone="error">
        <p className="whitespace-pre-line">{text}</p>
      </Banner>
    )
  const [before, after] = text.split(`\`${command}\``, 2)
  return (
    <Banner tone="error">
      <div className="flex flex-col items-start gap-2">
        <p>
          {after === undefined ? (
            <>
              {text} <code>{command}</code>
            </>
          ) : (
            <>
              {before}
              <code>{command}</code>
              {after}
            </>
          )}
        </p>
        {daemonId && login?.account_id && canLogin ? (
          <AccountLoginAction target={{ daemonId, node: node ?? undefined, runtime: login.runtime, account: login.account_id }} />
        ) : null}
      </div>
    </Banner>
  )
}
