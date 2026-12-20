import { AppWindow, Boxes, Code, Globe, Radio, Server, Smartphone, SquareCode, SquareTerminal, type LucideIcon } from 'lucide-react'
import { kindOfLabel, type SourceKindId } from '../model/facets'

/** What a source is drawn as and said as where it is only an icon (a row's last mark). */
export interface SourceKind {
  icon: LucideIcon
  /** What the source means, in words, for an icon that stands alone. */
  label: string
}

/** The registry of source kinds (`sourceKindOf`), by their stable ids. */
const KINDS: Record<SourceKindId, SourceKind> = {
  launched: { icon: Boxes, label: 'Started by muxtower' },
  adopted: { icon: SquareTerminal, label: 'Found in tmux' },
  headless: { icon: Server, label: 'Headless, no terminal' },
  cli: { icon: SquareTerminal, label: 'Remote Control: CLI' },
  desktop: { icon: AppWindow, label: 'Remote Control: desktop app' },
  ide: { icon: SquareCode, label: 'Remote Control: IDE' },
  mobile: { icon: Smartphone, label: 'Remote Control: mobile app' },
  web: { icon: Globe, label: 'Remote Control: web' },
  sdk: { icon: Code, label: 'Remote Control: SDK' },
  remote_control: { icon: Radio, label: 'Remote Control' },
}

/** Every source kind's words, for copy that must not list them by hand. */
export const SOURCE_LABELS: readonly string[] = Object.values(KINDS).map((k) => k.label)

/** A source's icon and words: its kind's, or, for a kind of null, the source said as given (`sourceOf`)
 *  under Remote Control's icon: only Remote Control carries an origin, so only its origins can be new to the
 *  app. */
export const sourceKind = (kind: SourceKindId | null, source: string): SourceKind =>
  kind ? KINDS[kind] : { icon: Radio, label: `Remote Control: ${source}` }

/** The icon of a source by its words (`sourceOf`: the sidebar knows sources so). */
export const sourceIcon = (source: string): LucideIcon => sourceKind(kindOfLabel(source), source).icon
