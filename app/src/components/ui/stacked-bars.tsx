import { cn } from '@/lib/cn'

/** A series' colour in a stacked chart: `faint` for what is plentiful and cheap, so it does not hide the
 *  rest; then the accent, the warning tone and the text's own colour. */
export type BarTone = 'faint' | 'accent' | 'warning' | 'strong'

const fills: Record<BarTone, string> = {
  faint: 'fill-chart-faint',
  accent: 'fill-accent',
  warning: 'fill-state-permission',
  strong: 'fill-fg',
}
const swatches: Record<BarTone, string> = {
  faint: 'bg-chart-faint',
  accent: 'bg-accent',
  warning: 'bg-state-permission',
  strong: 'bg-fg',
}

export interface BarSeries {
  name: string
  tone: BarTone
  /** Its total, said in the legend. */
  total: string
}

export interface Bar {
  label: string
  /** One value per series, in the series' order (the first at the bottom). */
  values: number[]
}

const HEIGHT = 124
const GAP = 10

/** Bars of stacked values (a day each), scaled to the tallest, with their labels under them; a plain SVG,
 *  read as one image (`label`), its figures in the legend (`BarLegend`). */
export function StackedBars({ bars, series, label }: { bars: Bar[]; series: BarSeries[]; label: string }) {
  const most = Math.max(1, ...bars.map((b) => b.values.reduce((n, v) => n + v, 0)))
  const width = 100
  return (
    <div className="flex flex-col gap-1.5">
      <svg
        role="img"
        aria-label={label}
        viewBox={`0 0 ${bars.length * (width + GAP) - GAP} ${HEIGHT}`}
        preserveAspectRatio="none"
        className="h-[124px] w-full"
      >
        {bars.map((bar, i) => {
          let top = HEIGHT
          return (
            <g key={bar.label + i} data-bar={bar.label}>
              {bar.values.map((value, s) => {
                const h = (value / most) * HEIGHT
                top -= h
                return h > 0 ? (
                  <rect key={s} x={i * (width + GAP)} y={top} width={width} height={h} className={fills[series[s]?.tone ?? 'strong']} />
                ) : null
              })}
            </g>
          )
        })}
      </svg>
      <div className="flex gap-2.5" aria-hidden>
        {bars.map((bar, i) => (
          <span key={bar.label + i} className="flex-1 text-center text-xs text-fg-muted">
            {bar.label}
          </span>
        ))}
      </div>
    </div>
  )
}

/** What each colour of a `StackedBars` is, with its total: two columns. */
export function BarLegend({ series }: { series: BarSeries[] }) {
  return (
    <dl className="grid grid-cols-2 gap-x-3 gap-y-2 text-sm">
      {[...series].reverse().map((s) => (
        <div key={s.name} className="flex items-center gap-2">
          <span aria-hidden className={cn('size-2.5 shrink-0 rounded-sm', swatches[s.tone])} />
          <dt className="flex-1 text-fg-muted">{s.name}</dt>
          <dd className="font-semibold tabular-nums">{s.total}</dd>
        </div>
      ))}
    </dl>
  )
}
