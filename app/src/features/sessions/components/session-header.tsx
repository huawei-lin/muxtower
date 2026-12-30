import { Webhook } from 'lucide-react'
import type { ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import { CutHead } from '@/components/ui/fit-line'
import { MetaLine, StateText } from '@/components/ui/meta-line'
import { PaneHeader } from '@/components/ui/pane'
import { ProjectInk } from '@/components/ui/project-hue'
import { stateLabel } from '@/lib/agent-state'
import type { Session } from '@/lib/api/types'
import { PHONE_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useProjectHue } from '../api/use-project-colours'
import { activeTriggersLabel, headerTags, modelInUse } from '../model/details'
import { STANDING_LABEL, displayState, projectGroupOf, standingOf } from '../model/facets'
import { SessionDetails } from './session-details'
import { StateBadge } from './state-badge'
import { StreamMark } from './stream-mark'

/** How each fact gives way on a narrow header, each cut with an ellipsis, never wrapped: the role and the
 *  machine at most a few words wide; as room runs out the project gives way first (a far larger shrink
 *  factor, so the others hardly move until it is at its least), then the role and the machine, each down to
 *  a letter, and only then the model, its name's start first and its effort last (on a phone a long state, "Has a question", can leave them that little); past that the line is
 *  cut at its end. The state, first on a phone, never shrinks; the ⓘ, after the line, always shows. */
const FIT = {
  role: 'min-w-5 max-w-28 shrink-1000 truncate', // a letter and the ellipsis
  project: 'min-w-0 shrink-1000000 sm:min-w-7', // its dot, a letter and the ellipsis; on a phone all of it
  machine: 'min-w-5 max-w-28 shrink-1000 truncate',
  model: 'flex min-w-5 max-w-44 shrink sm:max-w-72', // its name's start first, its effort last
} as const

/** The top of a session page, on the header grid (`components/ui/header-grid.tsx`): in its lead zone what
 *  shows the panes the layout hides (`zone`, from the page; none while they show); then the title block,
 *  one left edge for both lines: the name and its state, and under them, as plain text parted by "·", its
 *  role's name, project (its hue's dot and ink), machine and the model it works with, with its effort (one it
 *  lacks left out), then an ⓘ that opens every other fact about it (`SessionDetails`); and the page's actions.
 *  On a phone the model comes first, the machine is left out
 *  (the ⓘ says it) and the state is the first word of the second line, in its colour, so the name has the
 *  first line to itself. */
export function SessionHeader({
  daemonId,
  session,
  zone,
  actions,
}: {
  daemonId: string
  session: Session
  zone?: ReactNode
  actions?: ReactNode
}) {
  const phone = useMediaQuery(PHONE_QUERY)
  // On a phone the machine is left out of the line (the ⓘ still says it): the state takes its room.
  // The model comes right after the state there, so the project, which gives way first, ends the line.
  const listed = headerTags(session)
  const tags = phone
    ? [...listed.filter((t) => t.key === 'model'), ...listed.filter((t) => t.key === 'role' || t.key === 'project')]
    : listed
  const model = modelInUse(session)
  const grouped = projectGroupOf(session) // where it belongs, when a project (`belongs.ts`' first step): its colour's key
  const hue = useProjectHue(grouped)
  const kind = session.needs_attention ? session.pending?.kind : null
  const standing = standingOf(session)
  const other = standing && STANDING_LABEL[standing]
  const shown = displayState(session)
  const state = other ? <Badge>{other}</Badge> : <StateBadge state={shown} kind={kind} />
  const triggerBadge = activeTriggersLabel(session)
  return (
    <PaneHeader
      component="session header"
      zone={zone}
      title={
        <>
          <h1 className="min-w-0 truncate">{session.name}</h1>
          {phone ? null : state}
          {phone || !triggerBadge ? null : (
            <Badge tone="success" data-active-triggers="" title={triggerBadge.title}>
              <Webhook aria-hidden className="size-3 shrink-0" />
              <span className="max-w-36 truncate">{triggerBadge.text}</span>
            </Badge>
          )}
          <StreamMark daemonId={daemonId} />
        </>
      }
      subtitle={
        <MetaLine data-component="session meta" className="pt-0.5" trailing={<SessionDetails daemonId={daemonId} session={session} />}>
          {phone ? (
            <StateText key="state" state={other ? undefined : shown}>
              {other ?? stateLabel(shown, kind)}
            </StateText>
          ) : null}
          {phone && triggerBadge ? (
            <Badge key="triggers" tone="success" data-active-triggers="" title={triggerBadge.title} className="min-w-0 max-w-36 shrink">
              <Webhook aria-hidden className="size-3 shrink-0" />
              <span className="truncate">{triggerBadge.text}</span>
            </Badge>
          ) : null}
          {tags.map((t) =>
            t.key === 'project' ? (
              <ProjectInk key={t.key} data-tag={t.key} title={t.title} hue={t.text === grouped ? hue : null} className={FIT.project}>
                {t.text}
              </ProjectInk>
            ) : (
              <span key={t.key} data-tag={t.key} title={t.title} className={FIT[t.key]}>
                {t.key === 'model' && model ? <CutHead head={model.head} tail={model.tail} /> : t.text}
              </span>
            ),
          )}
        </MetaLine>
      }
      actions={actions}
    />
  )
}
