import { useNavigate } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'
import { Banner } from '@/components/ui/banner'
import { ink } from '@/components/ui/intents'
import { land } from '@/components/ui/landing'
import { Loading } from '@/components/ui/skeleton'
import type { PageGroup } from '../model/page-model'
import { useSettingsPage } from '../model/use-settings-page'
import { PairingHost, type OpenPairing } from '../panels/daemons-here'
import { GroupView } from './group-view'
import { MachinePicker, useHasChoice, type Picked } from './machine-picker'
import { RestartBanner } from './restart-banner'

/** A group with rows that are each machine's own (not the hub's for all): the picker applies. */
const perMachine = (g: PageGroup) => [...g.rows, ...g.more].some((r) => r.kind === 'server' && !r.view.hub_only)

/** Lands on `target` once it is drawn (a More opening, a sub-tree loading): tried for a moment, then given up.
 *  Either way `done` follows (the address drops the target, so Back or a reload does not land again). */
function useLanding(target: string | undefined, ready: boolean, done: () => void) {
  const doneRef = useRef(done)
  doneRef.current = done
  useEffect(() => {
    if (!target || !ready) return
    let tries = 0
    const tick = () => {
      if (land(target) || ++tries >= 20) doneRef.current()
      else frame = requestAnimationFrame(tick)
    }
    let frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [target, ready])
}

/**
 * A settings category: what waits for a restart, then its groups in page order. `on` (and `hub`, for a hub other
 * than the first): the machine the per-machine rows are of, picked atop each such group; `focus`: a row or a
 * group a search landed on, scrolled to and ringed.
 */
type CategoryProps = { category: string; focus?: string; on?: string; hub?: string }

export function CategoryPage(props: CategoryProps) {
  return <PairingHost key={props.category}>{(onPair) => <CategoryContents {...props} onPair={onPair} />}</PairingHost>
}

function CategoryContents({ category: id, focus, on, hub: hubId, onPair }: CategoryProps & { onPair: OpenPairing }) {
  const { hubs, hub, unknown, listed, nodeListed, loaded, change, changeError, categories } = useSettingsPage(hubId, on)
  const navigate = useNavigate()
  const choice = useHasChoice(hubs)
  const pending = Boolean(hub && (listed.isPending || nodeListed?.isPending))
  const landed = () =>
    void navigate({
      to: '/settings/$category',
      params: { category: id },
      search: { ...(hubId ? { hub: hubId } : {}), ...(on ? { on } : {}) },
      replace: true,
    })
  useLanding(focus, !pending, landed)
  if (unknown) return <p className={ink.hint}>Unknown daemon: this device is not paired with it.</p>
  if (pending) return <Loading />
  const category = categories.find((c) => c.id === id)
  if (!category) return <p className={ink.hint}>Nothing to set here.</p>
  const pick = ({ hub: next, node }: Picked) =>
    void navigate({
      to: '/settings/$category',
      params: { category: id },
      search: { ...(next !== hubs.at(0)?.id ? { hub: next } : {}), ...(node ? { on: node } : {}) },
      replace: true,
    })
  const picker = hub && choice ? <MachinePicker hubs={hubs} picked={{ hub: hub.id, node: on }} onPick={pick} /> : undefined
  return (
    <div className="flex flex-col gap-4">
      <RestartBanner loaded={loaded} />
      {listed.error ? <Banner tone="error">{listed.error.message}</Banner> : null}
      {nodeListed?.error ? (
        <Banner tone="error">
          {on}'s own settings could not be read ({nodeListed.error.message}): only the hub's are shown.
        </Banner>
      ) : null}
      {changeError ? <Banner tone="error">{changeError.message}</Banner> : null}
      {category.groups.map((g) => (
        <GroupView
          key={g.id}
          group={g}
          category={category.id}
          change={change}
          panelProps={{ hubs, hub, settings: listed.data, on, onPair }}
          hubParam={hubId}
          picker={perMachine(g) || (on && nodeListed?.error) ? picker : undefined}
          landing={focus}
        />
      ))}
    </div>
  )
}
