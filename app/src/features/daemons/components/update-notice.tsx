import { Check, Copy, X } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import { TextLink } from '@/components/ui/text-link'
import type { UpdateNotice } from '@/lib/api/types'
import { useDismissUpdate, useUpdateNotice } from '../api/use-update-notice'

/** A command to run by hand, with its copy button. */
export function CopyCommand({ command }: { command: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="flex items-start gap-2">
      <code className={`${ink.codeSmall} min-w-0 flex-1 break-all`}>{command}</code>
      <Button
        variant="ghost"
        size="icon-xs"
        aria-label={`Copy ${command}`}
        onClick={() =>
          void navigator.clipboard?.writeText(command).then(
            () => setCopied(true),
            () => setCopied(false),
          )
        }
      >
        {copied ? <Check /> : <Copy />}
      </Button>
    </div>
  )
}

function HowToUpdate({ notice }: { notice: UpdateNotice }) {
  const known = notice.install !== 'unknown'
  return (
    <div className={`${ink.body} ${look.panel} flex flex-col gap-1.5 p-3`}>
      <p className={ink.meta}>
        {known ? "On the daemon's machine:" : "On the daemon's machine, the one that matches how you installed it:"}
      </p>
      {notice.commands.map((c) => (
        <CopyCommand key={c} command={c} />
      ))}
      <p className={ink.meta}>
        Then restart <code className={ink.code}>muxtower serve</code>. Joined computers follow their hub as their{' '}
        <code className={ink.code}>[hub] update</code> says.{' '}
        <TextLink href={notice.changes_url} target="_blank" rel="noreferrer noopener">
          What changed
        </TextLink>
      </p>
    </div>
  )
}

/** A quiet line under a daemon's row when a newer muxtower is worth mentioning (the daemon decides: a week old,
 *  or an important release); How to update opens the command, and × hides it on every device for 7 days. */
export function UpdateNoticeLine({ daemonId }: { daemonId: string }) {
  const notice = useUpdateNotice(daemonId).data
  const dismiss = useDismissUpdate(daemonId)
  const [open, setOpen] = useState(false)
  if (!notice) return null
  const important = notice.important
  return (
    <div className="flex flex-col gap-2 pointer-coarse:gap-3" role="status" aria-label="muxtower update">
      <div className="flex items-center gap-1">
        <p className={`${important ? ink.noteWarning : ink.meta} min-w-0 flex-1`}>
          {important ? `Important (${important.reason}): ` : null}
          {notice.latest} is available · you have {notice.installed} ·{' '}
          <Button variant="link" size="xs" className="h-auto px-0" aria-expanded={open} onClick={() => setOpen(!open)}>
            how to update
          </Button>
        </p>
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label="Hide for 7 days"
          title="Hide for 7 days"
          disabled={dismiss.isPending}
          onClick={() => dismiss.mutate()}
        >
          <X />
        </Button>
      </div>
      {open ? <HowToUpdate notice={notice} /> : null}
    </div>
  )
}
