import { Link } from '@tanstack/react-router'
import { Button } from '@/components/ui/button'
import { Dot } from '@/components/ui/indicators'
import { Island } from '@/components/ui/island'
import { ink } from '@/components/ui/intents'
import { Popover } from '@/components/ui/popover'
import { useMediaQuery } from '@/lib/use-media-query'
import { usePlanUsage } from '../api/use-plan-usage'
import { useNow } from '@/lib/use-now'
import type { PlanAccount, UsageWindow } from '@/lib/api/types'
import {
  accountName,
  accountsOf,
  alertTone,
  chipFullest,
  chipLines,
  chipShort,
  chipWindows,
  countsDown,
  figureSaid,
  figureText,
  groupName,
  limitedUntil,
  loginsOf,
  nearestAccount,
  otherAccountsOf,
  resetsAt,
  staleMinutes,
  timeLeft,
  usedUp,
  windowTone,
} from '../model/plan-usage'
import { useIsland, usePlanUsagePrefs } from '../store'
import { AccountUsage, toneInk } from './account-usage'
import { OtherAccounts } from './other-accounts'
import { ISLAND } from './plan-usage-island'

/** Settings › Notifications › Plan usage, the group that lists the accounts (a `focus` lands on it). */
const PLAN_USAGE_SETTINGS = 'notifications.plan_usage'

/** From Tailwind `xl` the docked sidebar is 16rem: room for both windows on an account's line. */
const ROOMY_QUERY = '(min-width: 80rem)'

/**
 * The header chip: each account's 5-hour and weekly use and how long until each resets, live. Just numbers:
 * the warning tone only from the threshold up, danger while limited. `full` (the docked sidebar): a line per
 * account, figures aligned; below `xl`, or when a provider comes twice (longer names), each account's
 * fullest window only. `compact` (beside the list's search, or in the session's header where the layout shows the
 * session alone): the Default account nearest a limit, its fullest window. The figures are the Default accounts';
 * the tone and a dot count every account (`alertTone`), and an Other one pressing opens "Other accounts" in the details. A mouse resting on it (`Popover hover`), a tap, a held finger or the
 * keyboard opens every window with its exact reset (a sheet on a phone), live. While the island is out, the chip
 * gives it its name, so the island grows out of it and settles back into it.
 */
export function PlanUsageChip({ density }: { density: 'full' | 'compact' }) {
  const usage = usePlanUsage().data
  const threshold = usePlanUsagePrefs((s) => s.threshold)
  const out = useIsland((s) => s.shown !== null)
  const roomy = useMediaQuery(ROOMY_QUERY)
  const now = useNow()
  const accounts = accountsOf(usage)
  if (!accounts.length) return null
  const repeated = new Set(accounts.map((a) => a.provider)).size < accounts.length
  const only = density === 'compact' || !roomy || repeated
  const shown = density === 'full' ? accounts : [nearestAccount(accounts, threshold)]
  // The figures are the Default accounts'; the warning counts every account (`alertTone`): an Other one at the
  // threshold or limited tints the chip and marks it with a dot, and opens "Other accounts" in its details.
  const tone = alertTone(usage, threshold)
  const others = otherAccountsOf(usage)
  return (
    <Popover
      title="Plan usage"
      hover
      align={density === 'compact' ? 'end' : 'start'}
      trigger={
        <Button
          variant="plain"
          className={density === 'full' ? 'w-full min-w-0' : 'min-w-0'}
          aria-label="Plan usage"
          aria-description={tone === 'normal' ? undefined : 'An account is at its highlight or limited'}
        >
          <Island
            shape="chip"
            tone={tone}
            lead={tone === 'normal' ? undefined : <Dot tone={tone} className="size-1.5" />}
            name={out ? undefined : ISLAND}
            className={density === 'full' ? 'w-full' : 'h-9'}
            title={
              density === 'compact' ? (
                <CompactLine account={shown[0]!} now={now} threshold={threshold} />
              ) : (
                <span
                  className={`grid ${only ? 'grid-cols-[auto_auto]' : 'grid-cols-[auto_auto_auto]'} items-baseline justify-start gap-x-1 gap-y-0.5`}
                >
                  {shown.map((a) => (
                    <ChipLine
                      key={`${a.provider}:${a.account}`}
                      account={a}
                      accounts={accounts}
                      now={now}
                      threshold={threshold}
                      only={only}
                    />
                  ))}
                </span>
              )
            }
          />
        </Button>
      }
    >
      <div className="flex flex-col gap-4">
        {accounts.map((a) => (
          <AccountUsage key={`${a.provider}:${a.account}`} account={a} accounts={accounts} now={now} threshold={threshold} />
        ))}
        <OtherAccounts
          id="plan-usage-chip-others"
          accounts={others}
          logins={loginsOf(usage)}
          now={now}
          threshold={threshold}
          openWhenPressing
        />
        <Link to="/settings/$category" params={{ category: 'notifications' }} search={{ focus: PLAN_USAGE_SETTINGS }} className={ink.link}>
          Plan usage settings
        </Link>
      </div>
    </Popover>
  )
}

/** An account's cells in the chip's columns: "Claude · 5h 44% · 2h10m · wk 68% · 2d"; `only`, its fullest
 *  window alone. Limited, it says so and for how long. A reading that is old is quieter. Antigravity's groups of
 *  models each have a row, as what is left. */
function ChipLine({
  account,
  accounts,
  now,
  threshold,
  only,
}: {
  account: PlanAccount
  accounts: PlanAccount[]
  now: number
  threshold: number
  only: boolean
}) {
  const name = <span className={ink.strong}>{accountName(account, accounts)}</span>
  const quiet = staleMinutes(account, now) !== null ? ink.quiet : ''
  // Counting down, as its own screens do: a heading says so, then a row for each group of models. A row spans the
  // columns, so a long group name widens none of them; the resets are in the details. A group
  // used up shows that window alone and when it is back; the others keep their figures, still there to use.
  if (countsDown(account))
    return (
      <>
        <span className={`${quiet} col-span-full`}>
          {name} <span className={ink.meta}>· left</span>
        </span>
        {chipLines(account, only).map(({ model, windows }) => (
          <span key={model ?? ''} className={`${quiet} col-span-full flex items-baseline gap-x-1.5 pl-2`}>
            <span className={ink.meta}>{model ?? groupName(windows[0])}</span>
            {(usedUp(windows) ?? windows).map((w) => (
              <ChipFigure key={w.id} account={account} w={w} now={now} threshold={threshold} brief={!usedUp(windows)} />
            ))}
          </span>
        ))}
      </>
    )
  const until = limitedUntil(account)
  if (until !== null)
    return (
      <span className="contents">
        {name}
        <span className={`${ink.danger} col-span-2`}>limited · {timeLeft(until, now)}</span>
      </span>
    )
  return (
    <span className={`${quiet} contents`}>
      {name}
      {chipWindows(account, only).map((w) => (
        <ChipFigure key={w.id} account={account} w={w} now={now} threshold={threshold} />
      ))}
    </span>
  )
}

/** The compact chip's line, beside the list's search: the account nearest a limit, its fullest window's name and
 *  percent in its tone, "wk 68%" (its account, the reset and the rest are the popover's); limited, "limited · 1h12m".
 *  Short enough to leave the search its placeholder at every width. */
function CompactLine({ account, now, threshold }: { account: PlanAccount; now: number; threshold: number }) {
  const until = limitedUntil(account)
  if (until !== null) return <span className={ink.danger}>{`limited · ${timeLeft(until, now)}`}</span>
  const w = chipFullest(account)
  if (!w) return null
  return (
    <span className={staleMinutes(account, now) !== null ? ink.quiet : undefined}>
      {chipShort(w)} <span className={toneInk[windowTone(account, w, threshold)]}>{figureSaid(account, w)}</span>
    </span>
  )
}

/** `brief`: without how long until it resets. */
function ChipFigure({
  account,
  w,
  now,
  threshold,
  brief = false,
}: {
  account: PlanAccount
  w: UsageWindow
  now: number
  threshold: number
  brief?: boolean
}) {
  const reset = brief ? null : resetsAt(w)
  return (
    <span>
      {chipShort(w)} <span className={toneInk[windowTone(account, w, threshold)]}>{figureText(account, w)}</span>
      {reset === null ? null : ` · ${timeLeft(reset, now)}`}
    </span>
  )
}
