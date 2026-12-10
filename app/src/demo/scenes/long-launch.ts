import type { ConversationItem } from '@/lib/api/types'
import { ago, prompt, reply, teamTask, tool } from './session'

// `?long=<n>`: "Plan the launch" grown to n items over 20 days, as a conversation kept for weeks is
// (measuring how a long one opens, e2e). Made-up and deterministic: the same items on every visit.

const TOOLS: [string, (k: number) => string][] = [
  ['Read', (k) => `src/pricing/region-${k % 9}.ts`],
  ['Grep', (k) => `priceFor${k % 5 ? 'Region' : 'Plan'}`],
  [
    'Bash',
    (k) => `npm test -- pricing/${k % 7}\n\n PASS  pricing/${k % 7}.test.ts (${12 + (k % 9)} tests)\n Tests: ${12 + (k % 9)} passed`,
  ],
  ['Edit', (k) => `src/pricing/page-${k % 4}.tsx`],
  ['Write', (k) => `docs/launch/notes-${k % 6}.md`],
]

const ASKS = [
  'What is left on the checklist for the plans API?',
  'Check the regional prices against the finance sheet.',
  'Draft the FAQ section for the page.',
  'Why does the Brazil price round differently?',
  'Add a test for the fallback table.',
  'Summarise what changed since yesterday.',
]

/** Every fifth exchange is a teammate's task, not the owner's: its turn folds into one row. */
const TEAMMATE = { name: 'pricing review', role: 'reviewer', id: 'pricing-review' }
const TEAM_ASKS = [
  'Proof-read the Japanese price table and report back.',
  'Re-run the regional price audit; tell me what moved.',
  'Check the fallback flag is off on staging, then report.',
]

/** A reply of the kinds agents write: prose, a list, a code block, a table. */
function answer(k: number): string {
  switch (k % 4) {
    case 0:
      return `Done. The **${k % 9 ? 'regional' : 'default'}** prices now come from the API, and the page falls back to the table when it is slow to answer. ${'Nothing else changes for existing customers. '.repeat(1 + (k % 3))}`
    case 1:
      return `Three things are left:\n\n1. The rounding rule for currencies without cents.\n2. A note on taxes per region.\n3. The \`pricing.fallback\` flag, off by default.\n\nI would do them in that order.`
    case 2:
      return `The fix, in \`src/pricing/round.ts\`:\n\n\`\`\`ts\nexport function roundPrice(amount: number, currency: Currency): number {\n  const step = currency.cents ? 0.01 : 1\n  return Math.round(amount / step) * step\n}\n\`\`\`\n\nThe test covers each of the ${3 + (k % 5)} currencies.`
    default:
      return `| Region | Old | New |\n| --- | --- | --- |\n| EU | €${9 + (k % 4)} | €${10 + (k % 4)} |\n| UK | £${8 + (k % 3)} | £${9 + (k % 3)} |\n| US | $${10 + (k % 5)} | $${11 + (k % 5)} |\n\nEvery row matches the finance sheet.`
  }
}

/** `n` items before `last` (the scene's own, renumbered after them), from 20 days ago. */
export function longLaunch(n: number, last: ConversationItem[]): ConversationItem[] {
  const extra = Math.max(0, n - last.length)
  const span = 20 * 24 * 60 // minutes
  const out: ConversationItem[] = []
  let k = 0
  while (out.length < extra) {
    const at = (i: number) => ago(span - Math.floor(((out.length + i) / extra) * (span - 6000)))
    if (k % 5 === 2) out.push(teamTask(out.length + 1, TEAMMATE, { text: TEAM_ASKS[Math.floor(k / 5) % TEAM_ASKS.length]!, at: at(0) }))
    else out.push(prompt(out.length + 1, { text: ASKS[k % ASKS.length]!, at: at(0) }))
    for (let t = 0; t < 1 + (k % 4) && out.length < extra; t++) {
      const [name, text] = TOOLS[(k + t) % TOOLS.length]!
      out.push(tool(out.length + 1, { tool_name: name, text: text(k + t), status: (k + t) % 23 ? 'done' : 'error', at: at(0) }))
    }
    // Every tenth answer shows the page as the browser test saw it (a picture that loads after its row draws).
    const media = k % 10 === 5 ? [{ source: 'file' as const, kind: 'image' as const, path: 'e2e/shots/billing-vat.png' }] : []
    if (out.length < extra) out.push(reply(out.length + 1, { text: answer(k), at: at(1), media }))
    k++
  }
  return [...out, ...last.map((item, i) => ({ ...item, seq: extra + i + 1 }))]
}
