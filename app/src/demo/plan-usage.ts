import type { PlanAccount, PlanUsage, UsageWindow } from '@/lib/api/types'
import type { World } from './world'

/** The demo's plan usage: a Claude Max account two of the demo's machines are signed into, near the end of
 *  neither window, and a Codex Plus one whose only machine went quiet a while ago (its reading is old); under
 *  "Other accounts", a Claude Pro account build-box reads as its configured "work" account, near its 5-hour
 *  limit, and a Codex "personal" account whose login expired on mini. Times
 *  are from now, so the countdowns read the same whenever the demo is opened. Made up. On and off is the
 *  hub's setting (`plan_usage.enabled`, `settings.ts`). */
const minutes = (n: number) => new Date(Date.now() + n * 60_000).toISOString()

const w = (
  id: string,
  kind: UsageWindow['kind'],
  label: string,
  percent: number | null,
  inMinutes: number | null,
  model?: string,
): UsageWindow => ({
  id,
  kind,
  label,
  model: model ?? null,
  percent,
  resets_at: inMinutes === null ? null : minutes(inMinutes),
})

function accounts(): PlanAccount[] {
  return [
    {
      provider: 'claude',
      provider_label: 'Claude',
      account: 'a7f3c09e5d21',
      plan: 'max',
      default: true,
      limited_until: null,
      observed_at: minutes(-1),
      machines: [
        { machine: 'build-box', reported_at: minutes(-1) },
        { machine: 'laptop', reported_at: minutes(-3) },
      ],
      windows: [
        w('session', 'session', '5-hour session', 44, 130),
        w('weekly', 'weekly', 'Week, all models', 68, 3120),
        w('weekly:opus', 'weekly_scoped', 'Week, Opus', 61, 3120, 'opus'),
        w('weekly:sonnet', 'weekly_scoped', 'Week, Sonnet', null, null, 'sonnet'),
      ],
    },
    {
      provider: 'codex',
      provider_label: 'Codex',
      account: 'c21e5b4077aa',
      plan: 'plus',
      default: true,
      limited_until: null,
      observed_at: minutes(-12),
      machines: [{ machine: 'mini', reported_at: minutes(-12) }],
      windows: [w('session', 'session', '5 hours', 12, 220), w('weekly', 'weekly', 'Week', 31, 5880)],
    },
  ]
}

function others(): PlanAccount[] {
  return [
    {
      provider: 'claude',
      provider_label: 'Claude',
      account: 'e5d2b8a11f03',
      plan: 'pro',
      default: false,
      label: 'work',
      limited_until: null,
      observed_at: minutes(-2),
      machines: [{ machine: 'build-box', reported_at: minutes(-2), account_id: 'work', account_label: 'work' }],
      windows: [w('session', 'session', '5-hour session', 86, 48), w('weekly', 'weekly', 'Week, all models', 41, 4200)],
    },
  ]
}

export function planUsage(_world: World, enabled: boolean): PlanUsage {
  if (!enabled) return { enabled, accounts: [] }
  return {
    enabled,
    accounts: [...accounts(), ...others()],
    logins: [
      {
        machine: 'mini',
        provider: 'codex',
        provider_label: 'Codex',
        runtime: 'codex',
        account_id: 'personal',
        account_label: 'personal',
        state: 'expired',
      },
    ],
  }
}
