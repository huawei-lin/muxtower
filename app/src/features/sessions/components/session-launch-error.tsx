import { Banner } from '@/components/ui/banner'
import { ApiError } from '@/lib/api/client'
import type { ConflictResponse } from '@/lib/api/types'

export function SessionLaunchError({
  error,
  conflict,
  message,
}: {
  error?: Error
  conflict?: ConflictResponse | null
  message?: string | null
}) {
  const typed = conflict ?? (error instanceof ApiError ? error.conflict : undefined)
  const text = message ?? error?.message ?? typed?.detail
  const command = typed?.login?.login_command
  if (!text) return null
  if (!command) return <Banner tone="error">{text}</Banner>
  const [before, after] = text.split(`\`${command}\``, 2)
  return (
    <Banner tone="error">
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
    </Banner>
  )
}
