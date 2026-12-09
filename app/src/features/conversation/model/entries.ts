import type { ShownOutgoing } from '@/lib/outbox'
import type { Row, StepRow } from './rows'
import type { Mark } from './times'

/** One drawn row of the conversation's list, in order: the note that an earlier part is shown, its rows
 *  (each with the day or pause mark above it), then what was sent and is not in it yet. */
export type Entry = { kind: 'earlier' } | { kind: 'row'; row: Row; mark: Mark | null } | { kind: 'outgoing'; message: ShownOutgoing }

/** The list's entries. The next step the agent offers is left out while a message is on its way. */
export function conversationEntries(rows: Row[], marks: (Mark | undefined)[], pending: ShownOutgoing[], earlier: boolean): Entry[] {
  const out: Entry[] = earlier ? [{ kind: 'earlier' }] : []
  rows.forEach((row, i) => {
    if (row.kind === 'next' && pending.length) return
    out.push({ kind: 'row', row, mark: marks[i] ?? null })
  })
  for (const message of pending) out.push({ kind: 'outgoing', message })
  return out
}

/** A row's key, kept as items come and go: its first item's seq (a tool run's grows at its end). */
export function rowKey(row: Row | StepRow): string {
  if (row.kind === 'steps') return `s${rowKey(row.rows[0]!)}`
  if (row.kind === 'thinking') return `k${row.seq}`
  return row.kind === 'tools' ? `t${row.items[0]!.seq}` : `${row.kind === 'next' ? 'n' : ''}${row.item.seq}`
}

export function entryKey(entry: Entry): string {
  if (entry.kind === 'earlier') return 'earlier'
  if (entry.kind === 'outgoing') return `o${entry.message.id}`
  return rowKey(entry.row)
}

/** About how tall a line of text is, and how many characters fit on one. */
const LINE = 22
const PER_LINE = 70

/** Text's height, guessed from its lines and their length. */
const textHeight = (text: string | null | undefined) =>
  (text ?? '').split('\n').reduce((h, line) => h + Math.max(1, Math.ceil(line.length / PER_LINE)) * LINE, 0)

/** A guess at an entry's height before it is drawn and measured: the closer, the less the view moves as
 *  rows come into it. */
export function estimateEntry(entry: Entry): number {
  if (entry.kind === 'earlier') return 56
  if (entry.kind === 'outgoing') return 40 + Math.min(textHeight(entry.message.text), 8 * LINE)
  const mark = entry.mark ? 32 : 0
  const { row } = entry
  if (row.kind === 'tools' || row.kind === 'steps') return mark + 24
  if (row.kind === 'next') return mark + 120
  const media = (row.item.media?.length ?? 0) + (row.item.images?.length ?? 0) ? 120 : 0
  if (row.item.kind === 'prompt') return mark + media + 20 + Math.min(textHeight(row.item.text), 8 * LINE)
  if (row.item.kind === 'reply') return mark + media + textHeight(row.item.text)
  return mark + media + 48
}
