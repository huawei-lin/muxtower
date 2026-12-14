import { AppWindow, Boxes, Code, Globe, Radio, Server, Smartphone, SquareCode, SquareTerminal, type LucideIcon } from 'lucide-react'
import type { SOURCES } from '../model/facets'

/** What a source (`sourceOf`) is drawn as and said as where it is only an icon (a row's last mark): the
 *  registry of the kinds `sourceOf` gives. A source it does not list (an origin the app does not know yet)
 *  keeps its own words, under a generic icon. */
export interface SourceKind {
  icon: LucideIcon
  /** What the source means, in words, for an icon that stands alone. */
  label: string
}

const KINDS: Record<(typeof SOURCES)[number] | 'Remote Control', SourceKind> = {
  muxtower: { icon: Boxes, label: 'Started by muxtower' },
  tmux: { icon: SquareTerminal, label: 'Found in tmux' },
  Headless: { icon: Server, label: 'Headless, no terminal' },
  CLI: { icon: SquareTerminal, label: 'Remote Control: CLI' },
  'Desktop app': { icon: AppWindow, label: 'Remote Control: desktop app' },
  IDE: { icon: SquareCode, label: 'Remote Control: IDE' },
  'Mobile app': { icon: Smartphone, label: 'Remote Control: mobile app' },
  Web: { icon: Globe, label: 'Remote Control: web' },
  SDK: { icon: Code, label: 'Remote Control: SDK' },
  'Remote Control': { icon: Radio, label: 'Remote Control' },
}

/** The kind of a source label (`sourceOf`): its icon and its words. */
export const sourceKind = (source: string): SourceKind =>
  Object.hasOwn(KINDS, source) ? KINDS[source as keyof typeof KINDS] : { icon: Radio, label: `Remote Control: ${source}` }

/** The icon of a source label (`sourceOf`). */
export const sourceIcon = (source: string): LucideIcon => sourceKind(source).icon
