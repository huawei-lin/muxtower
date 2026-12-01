import { render } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { mergeItems } from '@/lib/api/conversation'
import type { ConversationItem } from '@/lib/api/types'
import { wrapper } from '@/test/render'
import { ConversationView } from './conversation-view'

const drawn = vi.hoisted(() => ({ count: 0 }))
vi.mock('@/components/ui/markdown', () => ({
  Markdown: ({ children }: { children: string }) => {
    drawn.count += 1
    return <div>{children}</div>
  },
}))

it('draws only the rows in view, and only the new row when a long conversation gets one more item', () => {
  let items: ConversationItem[] = []
  for (let seq = 1; seq <= 300; seq++) items = mergeItems(items, [{ seq, kind: 'reply', text: `Reply number ${seq}.` }])
  const source = { daemonId: 'd1', sessionId: 's1' }
  // In a query client, as in the app (the gallery reads which shared files are gone from its cache).
  const { rerender } = render(<ConversationView items={items} source={source} />, { wrapper: wrapper() })
  expect(drawn.count).toBeGreaterThan(0)
  expect(drawn.count).toBeLessThan(60) // a screenful and some each way, not 300
  drawn.count = 0
  items = mergeItems(items, [{ seq: 301, kind: 'reply', text: 'One more.' }])
  rerender(<ConversationView items={items} source={{ ...source }} />) // a new but equal source object
  expect(drawn.count).toBeLessThanOrEqual(1) // the new row, where it is drawn: none of the others again
})
