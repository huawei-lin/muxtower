import { clockAt, timeLeft } from '@/lib/time'
import type { LoginState, MachineLogin, PlanAccount, PlanProvider, PlanUsage, UsageWindow } from '@/lib/api/types'

/** A provider's name, for a daemon too old to say it (`provider_label`). */
export const PROVIDER_NAME: Record<PlanProvider, string> = { claude: 'Claude', codex: 'Codex', antigravity: 'Antigravity' }

/** A plan's provider as people read it: as the daemon says, else (an older daemon) by its own words. */
export function providerName(of: { provider: PlanProvider; provider_label?: string }) {
  return of.provider_label || PROVIDER_NAME[of.provider] || of.provider
}

/** How often the machines read their plans; a reading older than two of these is said with its age. */
export const POLL_MS = 5 * 60_000

export type Tone = 'normal' | 'warning' | 'danger'

const at = (iso: string | null | undefined) => (iso ? Date.parse(iso) : null)

/** An account some machine reads with its Default login (every account from a hub too old to say): the chip,
 *  the island and the list show these as they always have; the others go under "Other accounts". */
export const isDefault = (account: PlanAccount) => account.default !== false

const allOf = (usage: PlanUsage | undefined) => (usage?.enabled ? (usage.accounts ?? []) : [])

/** What the app shows: the Default logins' accounts while it is on, none while off. */
export const accountsOf = (usage: PlanUsage | undefined) => allOf(usage).filter(isDefault)

/** The accounts only configured accounts (`[[accounts]]`) read, one per subscription however many machines and
 *  accounts read it (the hub joins them, as it joins machines). */
export const otherAccountsOf = (usage: PlanUsage | undefined) => allOf(usage).filter((a) => !isDefault(a))

/** Every account, Default and Other: what the chip's warning (its tone and dot) counts, so a nearly
 *  spent Other account is never hidden behind a calmer Default one. The figures shown stay the Default's. */
export const everyAccountOf = allOf

/** Configured accounts a machine cannot read now, and why. */
export const loginsOf = (usage: PlanUsage | undefined): MachineLogin[] => (usage?.enabled ? (usage.logins ?? []) : [])

export const LOGIN_STATE: Record<LoginState, string> = {
  missing: 'not signed in',
  expired: 'login expired, sign in again',
  unreadable: 'sign-in unreadable now',
  idle: 'read once its CLI renews its sign-in',
}

export const windowsOf = (account: PlanAccount) => account.windows ?? []

/** Its percent as a whole figure, or null when the reply had none ("—"). */
export const percentOf = (w: UsageWindow) => (w.percent === null || w.percent === undefined ? null : Math.round(w.percent))

/** Antigravity's own screens count what is left of a limit, not what is used: its figures read the same way. */
export const countsDown = (account: Pick<PlanAccount, 'provider'>) => account.provider === 'antigravity'

/** The figure shown for a window: used, or what is left where the account counts down; null when not said. Tones,
 *  thresholds and order go by what is used (`percentOf`). */
export const figureOf = (account: PlanAccount, w: UsageWindow) =>
  w.percent === null || w.percent === undefined ? null : Math.round(countsDown(account) ? 100 - w.percent : w.percent)
export const figureText = (account: PlanAccount, w: UsageWindow) => {
  const p = figureOf(account, w)
  return p === null ? '—' : `${p}%`
}
/** The figure where no heading says which way it counts: "46% left", else "54%". */
export const figureSaid = (account: PlanAccount, w: UsageWindow) =>
  `${figureText(account, w)}${countsDown(account) && figureOf(account, w) !== null ? ' left' : ''}`

/** Its short name in the chip; only the 5-hour and the week's windows have one (the chip shows only them). */
export const windowShort = (w: UsageWindow) => (w.kind === 'session' ? '5h' : w.kind === 'weekly' ? 'wk' : null)

export const resetsAt = (w: UsageWindow) => at(w.resets_at)
export const limitedUntil = (a: PlanAccount) => at(a.limited_until)
const isLimited = (a: PlanAccount) => limitedUntil(a) !== null

const ORDER: Record<UsageWindow['kind'], number> = { session: 0, weekly: 1, other: 2, weekly_scoped: 3 }

const scoped = (w: UsageWindow) => w.kind === 'weekly_scoped' || !!w.model

/** The account-wide windows (the 5 hours, the week, then any other length); the per-model ones apart. */
export const mainWindows = (account: PlanAccount) =>
  windowsOf(account)
    .filter((w) => !scoped(w))
    .sort((a, b) => ORDER[a.kind] - ORDER[b.kind])
export const modelWindows = (account: PlanAccount) => windowsOf(account).filter(scoped)

/** A model's own pool of quota (Antigravity's "Claude & GPT"): it counts its own 5 hours, not only a weekly cap
 *  inside the plan's. Each is a line of its own in the chip. */
export function modelPools(account: PlanAccount) {
  const scopedWindows = modelWindows(account)
  const names = new Set(scopedWindows.filter((w) => w.kind === 'session').map((w) => w.model!))
  return [...names].map((model) => ({
    model,
    windows: scopedWindows.filter((w) => w.model === model && chipShort(w) !== null).sort((a, b) => ORDER[a.kind] - ORDER[b.kind]),
  }))
}

/** A window's short name in the chip: a pool's weekly one is "wk" too. */
export const chipShort = (w: UsageWindow) => windowShort(w) ?? (w.kind === 'weekly_scoped' ? 'wk' : null)

/** A plan as named ("max" → "Max"); null when not said. */
export const planName = (account: PlanAccount) => (account.plan ? account.plan.charAt(0).toUpperCase() + account.plan.slice(1) : null)

/** The account's key in short (a hash: its first characters tell accounts apart). */
export const shortKey = (account: PlanAccount) => account.account.slice(0, 4)

/** Its machines, each with the configured account it is read as there ("mac (work)"); a Default login's alone. */
export const machineNames = (account: PlanAccount) =>
  (account.machines ?? []).map((m) => (m.account_label ? `${m.machine} (${m.account_label})` : m.machine))

export function windowTone(account: PlanAccount, w: UsageWindow, threshold: number): Tone {
  const p = percentOf(w)
  if (isLimited(account) && (p ?? 0) >= 100) return 'danger'
  if (p !== null && p >= threshold) return 'warning'
  return 'normal'
}

export function accountTone(account: PlanAccount, threshold: number): Tone {
  if (isLimited(account)) return 'danger'
  return windowsOf(account).some((w) => windowTone(account, w, threshold) === 'warning') ? 'warning' : 'normal'
}

export const worst = (tones: Tone[]): Tone => (tones.includes('danger') ? 'danger' : tones.includes('warning') ? 'warning' : 'normal')

/** Minutes since it was read, when that is longer than two polls (its machines are away); else null. */
export function staleMinutes(account: PlanAccount, now: number) {
  const age = now - Date.parse(account.observed_at)
  return age > 2 * POLL_MS ? Math.round(age / 60_000) : null
}

/** How an account is named where several are listed: its provider; with its plan too when the provider comes
 *  twice ("Claude Max", "Claude Pro"); with its short key when even the plan is the same. */
export function accountName(account: PlanAccount, all: PlanAccount[]) {
  const name = providerName(account)
  if (!isDefault(account) && account.label) return `${name} · ${account.label}`
  const same = all.filter((a) => a.provider === account.provider)
  if (same.length < 2) return name
  const plan = planName(account)
  return plan && same.filter((a) => a.plan === account.plan).length < 2 ? `${name} ${plan}` : `${name} ${shortKey(account)}`
}

export { clockAt, timeLeft }

const fullest = (windows: UsageWindow[]) => windows.reduce((a, b) => ((percentOf(b) ?? -1) > (percentOf(a) ?? -1) ? b : a))

/** The chip's windows of an account (the 5 hours, the week), or (`only`) the fuller of them. */
export function chipWindows(account: PlanAccount, only = false) {
  const all = mainWindows(account).filter((w) => windowShort(w) !== null)
  return !only || all.length < 2 ? all : [fullest(all)]
}

/** What the provider calls the group a window belongs to ("5-hour, Gemini" → "Gemini"); null when not said. */
export const groupName = (w: UsageWindow | undefined) => w?.label.split(', ')[1] ?? null

/** The chip's lines for an account: its own windows, then each model pool's (`model` null for the first). */
export const chipLines = (account: PlanAccount, only = false) => [
  { model: null as string | null, windows: chipWindows(account, only) },
  ...modelPools(account).map((p) => ({
    model: p.model as string | null,
    windows: only && p.windows.length > 1 ? [fullest(p.windows)] : p.windows,
  })),
]

/** Of a group's windows, the one used up that is back last, alone; null with none used up. */
export function usedUp(windows: UsageWindow[]) {
  const [last] = windows.filter((w) => (percentOf(w) ?? 0) >= 100).sort((a, b) => (resetsAt(b) ?? 0) - (resetsAt(a) ?? 0))
  return last ? [last] : null
}

/** The fullest window the chip knows of an account, a model pool's included; undefined with none. */
export function chipFullest(account: PlanAccount) {
  const all = chipLines(account, true).flatMap((l) => l.windows)
  return all.length ? fullest(all) : undefined
}

/** The account nearest a limit: a limited one, else the one with the fullest 5-hour or weekly window. */
export function nearestAccount(accounts: PlanAccount[], threshold: number) {
  const rank = (a: PlanAccount) =>
    (accountTone(a, threshold) === 'danger' ? 1000 : 0) + (percentOf(chipFullest(a) ?? ({} as UsageWindow)) ?? -1)
  return accounts.reduce((a, b) => (rank(b) > rank(a) ? b : a))
}

/** What the island speaks of: an account that is limited, or a window at or over the threshold. */
export type IslandSubject =
  { kind: 'limited'; account: PlanAccount; until: number } | { kind: 'high'; account: PlanAccount; window: UsageWindow }

/** Every subject there is now, most pressing first: limited accounts, then windows by how full. A limited
 *  account is said once, as limited, not again for its full window. */
export function islandSubjects(accounts: PlanAccount[], threshold: number): IslandSubject[] {
  const limited: IslandSubject[] = accounts
    .filter(isLimited)
    .map((account) => ({ kind: 'limited', account, until: limitedUntil(account)! }))
  const high = accounts
    .filter((a) => !isLimited(a))
    .flatMap((account) =>
      windowsOf(account)
        .filter((w) => (percentOf(w) ?? -1) >= threshold)
        .map((window) => ({ kind: 'high' as const, account, window })),
    )
    .sort((a, b) => (percentOf(b.window) ?? 0) - (percentOf(a.window) ?? 0))
  return [...limited, ...high]
}

/** Its key. The island grows once for each, then not again while it lasts: a window stays over the
 *  threshold, an account stays limited; once it is no longer a subject (the window reset, the limit
 *  lifted), its key is forgotten and the next crossing grows again. Not by a reset time, which may move
 *  between readings. */
export const subjectKey = (s: IslandSubject) =>
  s.kind === 'limited'
    ? `limited:${s.account.provider}:${s.account.account}:${s.until}`
    : `high:${s.account.provider}:${s.account.account}:${s.window.id}`

/** The other accounts limited or at the threshold: each said in one line even while their section is folded,
 *  so a real limit is never hidden. */
/** The chip's tone: the worst of every account's (`everyAccountOf`), Other accounts included. */
export const alertTone = (usage: PlanUsage | undefined, threshold: number): Tone =>
  worst(everyAccountOf(usage).map((a) => accountTone(a, threshold)))

export const pressing = (accounts: PlanAccount[], threshold: number) => accounts.filter((a) => accountTone(a, threshold) !== 'normal')

/** That line: "limited · 1h12m", else its fullest window ("5h 85%"). */
export function pressingText(account: PlanAccount, now: number) {
  const until = limitedUntil(account)
  if (until !== null) return `limited · ${timeLeft(until, now)}`
  const [w] = windowsOf(account)
    .filter((x) => percentOf(x) !== null)
    .sort((x, y) => percentOf(y)! - percentOf(x)!)
  return w ? `${windowShort(w) ?? w.label} ${figureSaid(account, w)}` : ''
}
