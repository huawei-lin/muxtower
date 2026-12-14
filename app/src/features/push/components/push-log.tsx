import { useState } from 'react'
import { Disclosure } from '@/components/ui/disclosure'
import { ink, look } from '@/components/ui/intents'
import { pushClearStatus, pushClearText } from '@/lib/push-clear-status'
import type { PushLogRecord } from '@/lib/push-log'
import { usePushLog } from '../api/use-push-log'

/** Where the log is in Settings: `/settings/advanced#push-log` opens Diagnostics and lands on it. */
export const PUSH_LOG_ANCHOR = 'push-log'

const SHOWN = 40 // the newest; the daemon has them all (`push-clear` diagnostics)

/** A tag as `<first 4 of the daemon id>:<session>`: short, and a daemon id that changed still shows. */
const short = (tag: string) => {
  const at = tag.indexOf(':')
  return at < 0 ? tag : `${tag.slice(0, 4)}:${tag.slice(at + 1)}`
}
const list = (tags: string[]) => (tags.length ? tags.map(short).join(' ') : '–')
const time = (at: number) => new Date(at).toLocaleTimeString([], { hour12: false })
const event = (r: PushLogRecord) => (r.event === 'show' && r.kind ? `show ${r.kind}` : r.event)

/** Whether this device takes notifications away when asked, in one plain line (`pushClearStatus`), and,
 *  under Details (folded), the log it comes from: what this device's service worker did with pushes and
 *  notifications lately (`lib/push-log.ts`): what it showed, what a push (or the app) asked it to close,
 *  what was on screen then, what it showed the quiet notice under to replace it, what it closed and what it
 *  held back to leave one. Ids and times only. */
export function PushLog() {
  const { data } = usePushLog()
  const [details, setDetails] = useState(false)
  if (!data) return null // read in a moment: not "none" meanwhile
  const log = data
  const status = pushClearStatus(log.map((e) => e.record))
  const rows = log.slice(-SHOWN).reverse()
  return (
    <div className="flex flex-col gap-1">
      <p className={status.kind === 'failing' ? ink.noteWarning : ink.body}>{pushClearText(status)}</p>
      {rows.length ? (
        <Disclosure
          id="push-log-details"
          title="Details"
          label="Notification log details"
          level={3}
          open={details}
          onOpenChange={setDetails}
        >
          <div className="overflow-x-auto">
            <table className={look.logTable} aria-label="Notifications shown and closed on this device">
              <thead>
                <tr>
                  {['Time', 'Event', 'Tag', 'Asked to close', 'Shown before', 'Replaced', 'Closed', 'Held back'].map((h) => (
                    <th key={h} scope="col" className={`${ink.meta} pr-2 whitespace-nowrap`}>
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map(({ key, record: r }) => (
                  <tr key={key} className="align-top">
                    <td className="pr-2 whitespace-nowrap">{time(r.at)}</td>
                    <td className="pr-2 whitespace-nowrap">{event(r)}</td>
                    <td className="pr-2 whitespace-nowrap">{r.tag ? short(r.tag) : '–'}</td>
                    <td className="pr-2">{list(r.asked)}</td>
                    <td className="pr-2">
                      {r.event === 'show' || r.event === 'clear' || r.event === 'sweep'
                        ? `${r.present.length}: ${list(r.present.map((n) => n.tag))}`
                        : '–'}
                    </td>
                    <td className="pr-2">{list(r.replaced ?? [])}</td>
                    <td className="pr-2">{list(r.closed)}</td>
                    <td className="pr-2">{list(r.held)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Disclosure>
      ) : null}
    </div>
  )
}
