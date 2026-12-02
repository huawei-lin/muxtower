import type { ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import { MetaLine, StateText } from '@/components/ui/meta-line'
import { PaneHeader } from '@/components/ui/pane'
import { ProjectName } from '@/components/ui/project-hue'
import { stateLabel } from '@/lib/agent-state'
import type { Session } from '@/lib/api/types'
import { PHONE_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useProjectHue } from '../api/use-project-colours'
import { headerTags } from '../model/details'
import { projectGroupOf } from '../model/facets'
import { SessionDetails } from './session-details'
import { StateBadge } from './state-badge'
import { StreamMark } from './stream-mark'

/** How each fact gives way on a narrow header: the role and the machine at most a few words wide; as room
 *  runs out all three shrink together (by their widths), each cut with an ellipsis down to a few letters,
 *  so none is lost while another is whole; on a header narrower still the line is cut at its end. The ⓘ,
 *  after the line, always shows. */
const FIT = { role: 'min-w-8 max-w-28 truncate', project: 'min-w-10', machine: 'min-w-8 max-w-28 truncate' } as const

/** What the session is, when not its agent's state: interrupted, archived, offline. */
function standing(session: Session): string | null {
  return session.interrupted_at ? 'Interrupted' : session.archived_at ? 'Archived' : session.offline ? 'Offline' : null
}

/** The top of a session page, on the header grid (`components/ui/header-grid.tsx`): in its lead zone what
 *  shows the panes the layout hides (`zone`, from the page; none while they show); then the title block,
 *  one left edge for both lines: the name and its state, and under them, as plain text parted by "·", its
 *  role's name, project (its hue's dot and ink) and machine (one it lacks left out), then an ⓘ that opens
 *  every other fact about it (`SessionDetails`); and the page's actions. On a phone the state is the first
 *  word of the second line, in its colour, so the name has the first line to itself. */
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
  const tags = headerTags(session)
  const grouped = projectGroupOf(session) // where it belongs, when a project (`belongs.ts`' first step): its colour's key
  const hue = useProjectHue(grouped)
  const kind = session.needs_attention ? session.pending?.kind : null
  const other = standing(session)
  const state = other ? <Badge>{other}</Badge> : <StateBadge state={session.state} kind={kind} />
  return (
    <PaneHeader
      component="session header"
      zone={zone}
      title={
        <>
          <h1 className="min-w-0 truncate">{session.name}</h1>
          {phone ? null : state}
          <StreamMark daemonId={daemonId} />
        </>
      }
      subtitle={
        <MetaLine data-component="session meta" className="pt-0.5" trailing={<SessionDetails daemonId={daemonId} session={session} />}>
          {phone ? (
            <StateText key="state" state={other ? undefined : session.state}>
              {other ?? stateLabel(session.state, kind)}
            </StateText>
          ) : null}
          {tags.map((t) =>
            t.key === 'project' ? (
              <ProjectName key={t.key} data-tag={t.key} title={t.title} hue={t.text === grouped ? hue : null} className={FIT.project}>
                {t.text}
              </ProjectName>
            ) : (
              <span key={t.key} data-tag={t.key} title={t.title} className={FIT[t.key]}>
                {t.text}
              </span>
            ),
          )}
        </MetaLine>
      }
      actions={actions}
    />
  )
}
