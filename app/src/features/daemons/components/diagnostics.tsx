import { useLocation } from '@tanstack/react-router'
import { TriangleAlert } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { alertText } from '@/lib/daemons/usage'
import { WEB_LIMITS } from '@/lib/diagnostics'
import { inputText, webAlerts } from '@/lib/diagnostics-alerts'
import { useWebUsage } from '@/lib/use-web-usage'
import { Disclosure } from '@/components/ui/disclosure'
import { ink } from '@/components/ui/intents'
import { useDaemonsPagePrefs } from '../store'

/** The section's anchor: `/settings/advanced#diagnostics` opens it and lands on it. */
export const DIAGNOSTICS_ANCHOR = 'diagnostics'
/** How often the page's usage is read: open, to watch it move; folded, only for the warning beside the
 *  heading, as often as the mark by the app's name reads it. */
const OPEN_EVERY_MS = 2000
const FOLDED_EVERY_MS = 5000

const known = (value: number | null, unit: string) => (value === null ? 'unknown here' : `${value}${unit}`)
const times = (growth: number | null) => (growth === null ? '' : `, ${growth}× since the page settled`)
const ago = (at: number, now: number) => {
  const s = Math.max(0, Math.round((now - at) / 1000))
  return s < 60 ? `${s} s ago` : `${Math.floor(s / 60)} min ago`
}
const age = (ms: number) => {
  const minutes = Math.floor(ms / 60_000)
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

/** What this page costs on this device: what the live streams bring, how long a terminal takes to draw,
 *  how fast it answers keys and taps (the slow ones: what and where), how much its main thread is blocked,
 *  and its size (elements, the JS heap where the browser tells) against when it had settled. What is over a
 *  limit is said here first; only the severe reaches the mark by the app's name (`WebUsageMark`). Other
 *  features add their own below (`extra`: the push log, at `#<extraAnchor>`).
 *
 *  Open, it says first in plain words whether all is well (or what is over a limit); the numbers behind it
 *  are under Details, folded. Folded by default, remembered per device (`useDaemonsPagePrefs`). Folded, what
 *  is over a limit (and what `extra` says is wrong, `extraAlerts`) still shows beside the heading in one line, so a problem is never hidden behind the fold; the section is not
 *  opened for it, as a slow minute must not undo the owner's choice. A link to `#diagnostics` or to
 *  `#<extraAnchor>` opens it and scrolls there. */
export function Diagnostics({
  extra,
  extraAnchor,
  extraAlerts = [],
}: {
  extra?: ReactNode
  extraAnchor?: string
  /** What is wrong in `extra`, in a line each, said beside the heading while folded. */
  extraAlerts?: string[]
}) {
  const [details, setDetails] = useState(false)
  const open = useDaemonsPagePrefs((s) => s.diagnosticsOpen)
  const setOpen = useDaemonsPagePrefs((s) => s.setDiagnosticsOpen)
  const hash = useLocation({ select: (l) => l.hash })
  const [jump, setJump] = useState<string | null>(null)
  // Opened by a link: at once (no fold played), then to its target once it is drawn.
  useEffect(() => {
    if (hash !== DIAGNOSTICS_ANCHOR && hash !== extraAnchor) return
    setOpen(true)
    setJump(hash)
  }, [hash, extraAnchor, setOpen])
  useEffect(() => {
    if (!jump) return
    document.getElementById(jump)?.scrollIntoView?.({ block: 'start' })
  }, [jump])
  const web = useWebUsage(open ? OPEN_EVERY_MS : FOLDED_EVERY_MS)
  const alerts = webAlerts(web)
  const rows: [string, string][] = [
    ['Live updates', `${web.framesPerMinute} frame${web.framesPerMinute === 1 ? '' : 's'}, ${web.kbPerMinute} KB in the last minute`],
    ...(web.sessionResyncs
      ? [['Session list read again', `${web.sessionResyncs}× since loading: a change did not fit`] as [string, string]]
      : []),
    [
      'Drawing a terminal screen',
      web.renderAvgMs === null
        ? 'nothing drawn yet'
        : `${web.renderAvgMs} ms on average, ${web.renderMaxMs} ms at most (limit ${WEB_LIMITS.renderMs} ms)`,
    ],
    ['JS heap', known(web.heapMb, ` MB (limit ${WEB_LIMITS.heapMb} MB)`) + times(web.heapGrowth)],
    [
      'Answering keys and taps',
      web.inputP75Ms === null
        ? 'none slow enough to time yet'
        : `${web.inputP75Ms} ms p75, ${web.inputMaxMs} ms at most in the last 5 min (limit ${WEB_LIMITS.inputP75Ms} ms)`,
    ],
    [
      'Main thread blocked',
      `${Math.round(web.blockedShare * 100)}% of the last minute, ${web.longFramesPerMinute} long frame${web.longFramesPerMinute === 1 ? '' : 's'}` +
        (web.longestFrameMs === null ? '' : `; longest ${web.longestFrameMs} ms in 10 min`),
    ],
    ...(web.slowInputs.length
      ? [
          [
            `Over ${WEB_LIMITS.inputSlowMs} ms`,
            web.slowInputs.map((i) => `${inputText(i)}: ${i.ms} ms, ${ago(i.at, web.takenAt)}`).join(' · '),
          ] as [string, string],
        ]
      : []),
    [
      'Page elements',
      web.domNodes === null
        ? 'not counted yet'
        : `${web.domNodes}, ${web.domBounded ?? 0} of them terminal and conversation history (kept to a bound)` +
          (web.domSettled === null ? '' : `; the rest ${web.domSettled} once settled`) +
          times(web.domGrowth),
    ],
    ['Open for', age(web.ageMs)],
    [
      'Drawing with',
      web.renderer === null
        ? 'unknown here'
        : web.renderer.software
          ? `software (${web.renderer.name}): the browser lost GPU acceleration, restart it`
          : web.renderer.name,
    ],
  ]
  const wrong = [...alerts.map(alertText), ...extraAlerts]
  const summary =
    !open && wrong.length ? (
      <p className={`${ink.noteWarning} flex min-w-0 items-center gap-1`}>
        <TriangleAlert aria-hidden className="size-3.5 shrink-0" />
        <span className="truncate">
          {wrong[0]}
          {wrong.length > 1 ? ` (and ${wrong.length - 1} more)` : ''}
        </span>
      </p>
    ) : null
  return (
    <Disclosure
      id={DIAGNOSTICS_ANCHOR}
      title="Diagnostics"
      open={open}
      onOpenChange={(next) => {
        setJump(null)
        setOpen(next)
      }}
      still={jump !== null}
      aside={summary}
    >
      {alerts.length ? (
        alerts.map((a) => (
          <p key={a.metric} className={ink.noteWarning}>
            {alertText(a)}
          </p>
        ))
      ) : (
        <p className={ink.body}>This app runs smoothly on this device: nothing is over a limit.</p>
      )}
      <Disclosure id="diagnostics-details" title="Details" label="Diagnostics details" level={3} open={details} onOpenChange={setDetails}>
        <dl className={`${ink.body} grid grid-cols-[auto_1fr] gap-x-4 gap-y-1`}>
          {rows.map(([name, value]) => (
            <div key={name} className="contents">
              <dt className={ink.quiet}>{name}</dt>
              <dd className={ink.count}>{value}</dd>
            </div>
          ))}
        </dl>
      </Disclosure>
      {extra ? (
        <div id={extraAnchor} className="scroll-mt-4">
          {extra}
        </div>
      ) : null}
    </Disclosure>
  )
}
