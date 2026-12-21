import { dayLabel } from '@/lib/time'

/** A run of things that happened on one day, in this device's zone: "Today", "Yesterday", "Fri, Dec 18". */
export interface Day<T> {
  label: string
  items: T[]
}

/** `items` (newest first) put under their days, in the order given; `at` says when each happened. */
export function byDay<T>(items: readonly T[], at: (item: T) => string, now: Date): Day<T>[] {
  const days: Day<T>[] = []
  for (const item of items) {
    const label = dayLabel(new Date(at(item)), now)
    const last = days.at(-1)
    if (last?.label === label) last.items.push(item)
    else days.push({ label, items: [item] })
  }
  return days
}
