import { Link, useNavigate } from '@tanstack/react-router'
import { useMemo, useState, type ReactNode } from 'react'
import { ink, look } from '@/components/ui/intents'
import { Input } from '@/components/ui/input'
import { navItemClass } from '@/components/ui/nav'
import type { PageCategory } from '../model/page-model'
import { search, searchIndex, type SearchEntry } from '../model/search'
import { SETTINGS_SLIDE } from '../model/slide'
import { panel } from '../panels/registry'

/** Where a result goes: a sub-page's panel to its page; a row, or a panel drawn in a group, to its category,
 *  landing on it (`focus`: the row, or the group). */
export function destination(e: SearchEntry) {
  if (e.target.kind === 'panel' && e.target.page)
    return { to: '/settings/$category/$page', params: { category: e.category, page: e.target.id } } as const
  const focus = e.target.kind === 'row' ? e.target.key : e.group
  return { to: '/settings/$category', params: { category: e.category }, search: { focus } } as const
}

/**
 * The settings' search: a box, and under it what it finds (each with where it is), best first, in place of
 * `children` (the categories) while there is a query. Picking one goes there and lands on it; Enter picks the
 * first, Escape clears.
 */
export function SettingsSearch({ categories, children }: { categories: PageCategory[]; children: ReactNode }) {
  const [query, setQuery] = useState('')
  const navigate = useNavigate()
  const entries = useMemo(() => searchIndex(categories, panel), [categories])
  const found = useMemo(() => search(entries, query), [entries, query])
  const go = (e: SearchEntry) => {
    setQuery('')
    void navigate({ ...destination(e), viewTransition: SETTINGS_SLIDE })
  }
  return (
    <div className="flex flex-col gap-2">
      <Input
        type="search"
        aria-label="Search settings"
        placeholder="Search settings"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && found[0]) go(found[0])
          if (e.key === 'Escape') setQuery('')
        }}
      />
      {/* Said to a screen reader as the results change. */}
      <p aria-live="polite" className="sr-only">
        {query.trim() ? (found.length ? `${found.length} ${found.length === 1 ? 'setting' : 'settings'} found` : 'No setting matches') : ''}
      </p>
      {query.trim() ? (
        found.length ? (
          <ul aria-label="Settings found" className={`${look.list} flex flex-col`}>
            {found.map((e) => (
              <li key={`${e.category}:${e.target.kind === 'row' ? e.target.key : e.target.id}`}>
                <Link {...destination(e)} viewTransition={SETTINGS_SLIDE} onClick={() => setQuery('')} className={navItemClass}>
                  <span className="flex min-w-0 flex-col">
                    <span className={`${ink.label} truncate`}>{e.label}</span>
                    <span className={`${ink.meta} truncate`}>{e.where}</span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <p className={`${ink.hint} px-1`}>No setting matches “{query.trim()}”.</p>
        )
      ) : (
        children
      )}
    </div>
  )
}
