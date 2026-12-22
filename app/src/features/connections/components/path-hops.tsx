import { CircleHelp, Cloud, Globe, House, Laptop, MonitorSmartphone, Network, Server } from 'lucide-react'
import { PathHop, PathHops } from '@/components/ui/path-hop'
import type { Hop } from '../model/words'

const MARK: Record<Hop['mark'], typeof Cloud> = {
  device: MonitorSmartphone,
  daemon: Server,
  internet: Globe,
  loopback: Laptop,
  lan: House,
  direct: House,
  tailscale: Network,
  funnel: Globe,
  cloudflare: Cloud,
  proxy: CircleHelp,
  unknown: CircleHelp,
}

/** The path drawn, from this device to the computer the row is about. */
export function PathDrawn({ hops, label }: { hops: Hop[]; label: string }) {
  return (
    <PathHops label={label}>
      {hops.map((hop, i) => {
        const Mark = MARK[hop.mark]
        return <PathHop key={i} icon={<Mark aria-hidden />} title={hop.title} sub={hop.sub} tone={hop.tone} />
      })}
    </PathHops>
  )
}
